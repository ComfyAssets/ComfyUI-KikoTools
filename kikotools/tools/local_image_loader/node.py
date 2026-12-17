"""Local Image Loader node for ComfyUI."""

import io
import json
import logging
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

import torch

from ...base.allowed_folders import (
    NOT_ALLOWED,
    AllowedFolder,
    FolderNotAllowedError,
    allowed_folders,
    resolve_allowed,
    resolve_in,
    waiting_folder_count,
)
from ...base.allowed_folders_file import SETTINGS_LABEL, prepare_settings, settings_path
from ...base.base_node import ComfyAssetsBaseNode
from ...base.request_guard import read_json_post
from .logic import (
    create_empty_tensor,
    has_media_extension,
    list_subdirectories,
    load_image_from_path,
    load_ref_image,
    match_refs_to_first,
    resolve_media,
    scan_directory,
)

try:
    from aiohttp import web
except ImportError:  # pragma: no cover - aiohttp ships with ComfyUI
    web = None

logger = logging.getLogger(__name__)

MEDIA_KINDS = ("image", "video", "audio")
MAX_PER_PAGE = 200
DEFAULT_PER_PAGE = 50
MAX_DIRECTORY_SUGGESTIONS = 50
MAX_REFS = 256
# Stands for the picks of a workflow that are not allowed, without their paths, so that
# a run stops instead of going on without them.
REFUSED_KEY = "not_allowed"
MOVED_KEY = "saved_paths_noted_in"
FOLDER_NOT_ALLOWED = (
    "The folder last opened in the Local Image Loader is not allowed. Open an allowed "
    "folder in the node and run again. Or the person who runs ComfyUI can allow this "
    f"one: add it to {SETTINGS_LABEL} and run again."
)
PICK_NOT_ALLOWED = (
    "An image or ref picked in the Local Image Loader is not in an allowed folder. "
    f"The person who runs ComfyUI can allow it: add its folder to {SETTINGS_LABEL}, "
    "click Refresh in the node and run again. Or pick another one, or clear the pick."
)

NODE_DIR = os.path.dirname(os.path.abspath(__file__))
SELECTIONS_FILE = os.path.join(NODE_DIR, "selections.json")
CONFIG_FILE = os.path.join(NODE_DIR, "config.json")


def load_selections() -> Dict[str, Any]:
    """Load node selections from file."""
    if not os.path.exists(SELECTIONS_FILE):
        return {}
    try:
        with open(SELECTIONS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def save_selections(data: Dict[str, Any]) -> None:
    """Save node selections to file."""
    try:
        with open(SELECTIONS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
    except Exception as e:
        logger.error("Error saving selections: %s", e)


def load_config() -> Dict[str, Any]:
    """Load configuration from file."""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):  # missing, unreadable or not JSON
        return {}
    return data if isinstance(data, dict) else {}


def save_config(data: Dict[str, Any]) -> None:
    """Save configuration to file."""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        logger.error("Error saving config: %s", e)


def prepare_allowed_folders() -> None:
    """At startup: make sure the settings file exists, and note old saved folders in it.

    Older versions kept the folders in config.json. They are written down there,
    commented out, for the operator to allow again. That happens once per file.
    """
    config, settings = load_config(), settings_path()
    if settings is None:
        return
    saved = config.get("saved_paths")
    has_old = isinstance(saved, list) and bool(saved)
    if config.get(MOVED_KEY) == settings:
        has_old = False
    try:
        prepare_settings(saved if has_old else ())
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("Cannot prepare %s: %s", SETTINGS_LABEL, error)
        return
    if has_old:
        save_config({**config, MOVED_KEY: settings})


class LocalImageLoaderNode(ComfyAssetsBaseNode):
    """Node for loading images from local filesystem with a visual gallery interface."""

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        """Define input types for the node."""
        return {
            "required": {},
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = (
        "IMAGE",
        "STRING",
        "STRING",
        "H3_REF_LIST",
        "IMAGE",
    )
    RETURN_NAMES = (
        "image",
        "info",
        "folder",
        "refs",
        "refs_preview",
    )
    OUTPUT_TOOLTIPS = (
        "The selected image.",
        "The selected image's metadata as JSON.",
        "The folder the gallery shows, e.g. a training dataset to pass on by path.",
        "The picked photos, in pick order and matched to the first photo's size, for Create H3 RefMod's refs_bundle input.",
        "The same photos as one image batch, to preview what gets encoded. It shares memory with refs.",
    )
    FUNCTION = "load_media"
    CATEGORY = "🫶 ComfyAssets/💾 Images"

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        """Check if node state has changed."""
        if os.path.exists(SELECTIONS_FILE):
            return os.path.getmtime(SELECTIONS_FILE)
        return float("inf")

    def load_media(
        self, unique_id: str
    ) -> Tuple[torch.Tensor, str, str, List[torch.Tensor], torch.Tensor]:
        """
        Load selected media based on node's unique ID.

        Args:
            unique_id: Unique identifier for this node instance

        Returns:
            Tuple of (image tensor, info string, folder path, refs list, refs batch)
        """
        saved = load_selections().get(str(unique_id), {})
        folders = allowed_folders()

        if any(_is_refused(saved, kind) for kind in ("image", "refs")):
            raise FolderNotAllowedError(PICK_NOT_ALLOWED)

        image, info, folder = self._load_image(_picked_path(saved, "image"), folders)

        # The folder the gallery shows wins over the picked image's folder, so
        # browsing to a dataset is enough to pass it on.
        shown = _picked_path(saved, "folder")
        if shown:
            real = _require_allowed(shown, folders, FOLDER_NOT_ALLOWED)
            if os.path.isdir(real):
                folder = real

        refs, preview = _share_memory(self._load_refs(saved.get("refs"), folders))
        return (image, info, folder, refs, preview)

    @staticmethod
    def _load_image(
        path: Any, folders: Sequence[AllowedFolder]
    ) -> Tuple[torch.Tensor, str, str]:
        """(image, info, folder) of the picked image, or empty ones without it."""
        empty = (create_empty_tensor(), "", "")
        if not path:
            return empty
        # Load the resolved path that was checked, so a link changed after the check
        # can't redirect the read.
        real = _require_allowed(path, folders)
        if not has_media_extension(real):
            logger.warning("Not an image: %s", path)
            return empty
        if not os.path.exists(real):
            return empty
        try:
            image, metadata = load_image_from_path(real)
        except Exception as e:
            logger.error("Error loading image: %s", e)
            return empty
        info = json.dumps(metadata, indent=4, ensure_ascii=False)
        return image, info, os.path.dirname(real)

    @staticmethod
    def _load_refs(picked: Any, folders: Sequence[AllowedFolder]) -> List[torch.Tensor]:
        """Load picked refs in order, skipping files that are gone or not images."""
        paths = picked.get("paths") if isinstance(picked, dict) else None
        if not isinstance(paths, list):
            return []
        images = []
        for path in paths:
            if not isinstance(path, str) or not path:
                continue
            real = _require_allowed(path, folders)
            if not has_media_extension(real) or not os.path.isfile(real):
                logger.warning("Skipping unavailable ref: %s", path)
                continue
            try:
                images.append(load_ref_image(real))
            except Exception as e:
                logger.warning("Skipping ref %s: %s", path, e)
        return match_refs_to_first(images)


def _picked_path(saved: Dict[str, Any], kind: str) -> Any:
    """The path stored for one kind of selection, or None."""
    entry = saved.get(kind)
    return entry.get("path") if isinstance(entry, dict) else None


def _is_refused(saved: Dict[str, Any], kind: str) -> bool:
    """Whether the workflow came with picks of this kind that are not allowed."""
    entry = saved.get(kind)
    return isinstance(entry, dict) and entry.get(REFUSED_KEY) is True


def _require_allowed(
    path: Any, folders: Sequence[AllowedFolder], message: str = PICK_NOT_ALLOWED
) -> str:
    """The real path, or an error that tells the user how to allow the folder."""
    real = resolve_in(path, folders)
    if real is None:
        logger.warning("Not in an allowed folder: %s", path)
        raise FolderNotAllowedError(message)
    return real


def _share_memory(
    refs: List[torch.Tensor],
) -> Tuple[List[torch.Tensor], torch.Tensor]:
    """(refs, preview batch), where each ref is a view of the batch.

    One copy: each ref's own tensor is freed as it is copied.
    """
    if not refs:
        return refs, create_empty_tensor()
    preview = torch.empty((len(refs), *refs[0].shape[1:]), dtype=refs[0].dtype)
    for i, ref in enumerate(refs):
        preview[i] = ref[0]
        refs[i] = preview[i : i + 1]
    return refs, preview


# ---------------------------------------------------------------------------
# API route handlers (module level so they can be tested without a server)
# ---------------------------------------------------------------------------


def _error(status: int, message: str):
    return web.json_response({"status": "error", "error": message}, status=status)


def _check_file(filepath: Any, kinds: Tuple[str, ...] = ("image",)):
    """Validate a requested file. Returns (resolved_path, error_response)."""
    if not isinstance(filepath, str) or not filepath or "\0" in filepath:
        return None, web.Response(status=400)
    real = resolve_media(filepath, allowed_folders(), kinds)
    if real is None:
        return None, web.Response(status=403)
    if not os.path.isfile(real):
        return None, web.Response(status=404)
    return real, None


def _parse_paging(query) -> Tuple[int, int]:
    """Parse page/per_page; raises ValueError on garbage."""
    page = int(query.get("page", 1))
    per_page = int(query.get("per_page", DEFAULT_PER_PAGE))
    if page < 1:
        raise ValueError("page must be >= 1")
    return page, max(1, min(per_page, MAX_PER_PAGE))


def _store_pick(node_id: Any, kind: str, entry: Optional[Dict[str, Any]]) -> None:
    """Replace one kind of selection of a node, or remove it with None."""
    selections = load_selections()
    kept = selections.get(str(node_id), {})
    kept = {key: value for key, value in kept.items() if key != kind}
    if entry is not None:
        kept[kind] = entry
    save_selections({**selections, str(node_id): kept})


def _refuse_pick(data: Dict[str, Any], kind: str):
    """Answer 403. Picks saved in a workflow also stop its runs until they work."""
    if data.get("from_workflow") is True:
        _store_pick(data["node_id"], kind, {REFUSED_KEY: True})
    return _error(403, NOT_ALLOWED)


async def set_node_selection(request):
    """Store the selected media or folder for a node (in allowed folders only).

    A path of null clears the selection. ``from_workflow`` marks a pick that the panel
    restores, as opposed to a click.
    """
    data, refusal = await read_json_post(request)
    if refusal:
        return _error(*refusal)

    node_id = data.get("node_id")
    path = data.get("path")
    media_type = data.get("type")
    if node_id is None or media_type not in ("folder", *MEDIA_KINDS):
        return _error(400, "Missing required data.")
    if "path" in data and path is None:
        _store_pick(node_id, media_type, None)
        return web.json_response({"status": "ok"})
    if not isinstance(path, str) or not path or "\0" in path:
        return _error(400, "Missing required data.")

    if media_type == "folder":
        # The folder the gallery is showing, output as a path.
        real = resolve_allowed(path)
        allowed = real is not None and os.path.isdir(real)
    else:
        # The frontend also selects video/audio; load_media only ever reads images.
        allowed = resolve_media(path, allowed_folders(), MEDIA_KINDS) is not None
    if not allowed:
        return _refuse_pick(data, media_type)

    _store_pick(node_id, media_type, {"path": path})
    return web.json_response({"status": "ok"})


async def get_node_selection(request):
    """The image a run of this node would use, for workflows that do not name it.

    Older versions kept the picked image only here. A path that is not allowed is not
    returned.
    """
    saved = load_selections().get(str(request.query.get("node_id", "")), {})
    path = _picked_path(saved, "image")
    allowed = bool(path) and resolve_allowed(path) is not None
    refused = _is_refused(saved, "image") or (bool(path) and not allowed)
    return web.json_response(
        {"image": path if allowed else "", "error": NOT_ALLOWED if refused else ""}
    )


async def set_node_refs(request):
    """Store the picked ref photos for a node (images in allowed folders only)."""
    data, refusal = await read_json_post(request)
    if refusal:
        return _error(*refusal)

    node_id = data.get("node_id")
    paths = data.get("paths")
    if (
        node_id is None
        or not isinstance(paths, list)
        or not all(isinstance(p, str) and p and "\0" not in p for p in paths)
    ):
        return _error(400, "Missing required data.")
    if len(paths) > MAX_REFS:
        return _error(400, f"At most {MAX_REFS} refs.")

    folders = allowed_folders()
    if not all(resolve_media(path, folders) for path in paths):
        return _refuse_pick(data, "refs")

    _store_pick(node_id, "refs", {"paths": paths})
    return web.json_response({"status": "ok"})


async def get_allowed_folders(request):
    """The allowed folders for the menu, and how to allow another one.

    ``waiting`` counts folders an older version saved that are not allowed (yet).
    """
    return web.json_response(
        {
            "folders": [folder.path for folder in allowed_folders()],
            "settings_file": SETTINGS_LABEL,
            "waiting": waiting_folder_count(),
        }
    )


def _wants(query, name: str, default: str) -> bool:
    return query.get(name, default).lower() == "true"


def _list_media(
    real: str, shown_as: str, query, folders: Sequence[AllowedFolder]
) -> List[Dict[str, Any]]:
    """The items of a checked folder, with their paths spelled as the user did."""
    items = scan_directory(
        real,
        _wants(query, "show_videos", "false"),
        _wants(query, "show_audio", "false"),
        query.get("sort_by", "name"),
        query.get("sort_order", "asc"),
        _wants(query, "hide_dot_folders", "true"),
        folders,
    )
    return [{**item, "path": os.path.join(shown_as, item["name"])} for item in items]


def _parent_of(directory: str, folders: Sequence[AllowedFolder]) -> Optional[str]:
    """The folder above, or None when it is not inside an allowed folder."""
    parent = os.path.dirname(directory)
    if parent == directory or resolve_in(parent, folders) is None:
        return None
    return parent


async def get_local_images(request):
    """List images and sub-directories of a directory inside an allowed folder."""
    query = request.query
    directory = query.get("directory", "")
    if not directory or "\0" in directory:
        return _error(400, "Directory is required.")
    try:
        page, per_page = _parse_paging(query)
    except ValueError:
        return _error(400, "Invalid page or per_page.")

    folders = allowed_folders()
    real = resolve_in(directory, folders)
    if real is None:
        return _error(403, NOT_ALLOWED)
    if not os.path.isdir(real):
        return _error(404, "Directory not found.")

    # Normalize path (trailing slashes etc.) but keep the user-visible spelling
    directory = os.path.normpath(directory)
    save_config({**load_config(), "last_path": directory})
    try:
        items = _list_media(real, directory, query, folders)
    except Exception:
        logger.exception("Error scanning directory %s", directory)
        return _error(500, "Error reading directory.")

    start = (page - 1) * per_page
    return web.json_response(
        {
            "items": items[start : start + per_page],
            "total_pages": (len(items) + per_page - 1) // per_page,
            "current_page": page,
            "current_directory": directory,
            "parent_directory": _parent_of(directory, folders),
        }
    )


async def get_last_path(request):
    """Return the last used directory path while its folder is allowed."""
    last = load_config().get("last_path", "")
    return web.json_response({"last_path": last if resolve_allowed(last) else ""})


async def list_directories(request):
    """Complete a folder path that is being typed, inside the allowed folders only.

    Any other path gets the same empty answer, whether or not it exists.
    """
    path = request.query.get("path", "")
    try:
        names = list_subdirectories(path, allowed_folders(), MAX_DIRECTORY_SUGGESTIONS)
    except OSError:
        logger.warning("Cannot list folders for %s", path)
        names = []
    return web.json_response({"directories": names})


async def get_thumbnail(request):
    """Return a thumbnail of an allowed image."""
    real, error = _check_file(request.query.get("filepath"))
    if error is not None:
        return error

    try:
        from PIL import Image

        with Image.open(real) as img:
            has_alpha = img.mode == "RGBA" or (
                img.mode == "P" and "transparency" in img.info
            )
            img = img.convert("RGBA") if has_alpha else img.convert("RGB")
            img.thumbnail([320, 320], Image.LANCZOS)

            buffer = io.BytesIO()
            fmt, content_type = (
                ("PNG", "image/png") if has_alpha else ("JPEG", "image/jpeg")
            )
            img.save(buffer, format=fmt, quality=90 if fmt == "JPEG" else None)
        return web.Response(body=buffer.getvalue(), content_type=content_type)
    except Exception:
        logger.exception("Error generating thumbnail for %s", real)
        return web.Response(status=500)


async def view_image(request):
    """Serve a full-size allowed media file (image, video or audio)."""
    real, error = _check_file(request.query.get("filepath"), MEDIA_KINDS)
    if error is not None:
        return error
    return web.FileResponse(real)


# Setup API routes
try:
    import server

    prompt_server = server.PromptServer.instance
    _routes = prompt_server.routes
    _prefix = "/kiko_local_image_loader"
    _routes.post(f"{_prefix}/set_node_selection")(set_node_selection)
    _routes.get(f"{_prefix}/get_node_selection")(get_node_selection)
    _routes.post(f"{_prefix}/set_node_refs")(set_node_refs)
    _routes.get(f"{_prefix}/allowed_folders")(get_allowed_folders)
    _routes.get(f"{_prefix}/images")(get_local_images)
    _routes.get(f"{_prefix}/get_last_path")(get_last_path)
    _routes.get(f"{_prefix}/list_directories")(list_directories)
    _routes.get(f"{_prefix}/thumbnail")(get_thumbnail)
    _routes.get(f"{_prefix}/view")(view_image)
    prepare_allowed_folders()
except ImportError:
    # Server not available during testing
    pass
