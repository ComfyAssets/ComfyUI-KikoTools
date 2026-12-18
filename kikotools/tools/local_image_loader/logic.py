"""Core logic for Local Image Loader."""

import os
import json
import stat
import torch
import math
import numpy as np
import torch.nn.functional as F
from PIL import Image, ImageOps
from typing import Callable, Tuple, Dict, Any, List, Optional, Iterable, Sequence

from ...base.allowed_folders import AllowedFolder, leads_outside, resolve_in


def get_supported_extensions() -> Dict[str, List[str]]:
    """Get supported file extensions by type."""
    return {
        "image": [".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp"],
        "video": [".mp4", ".webm", ".mov", ".mkv", ".avi"],
        "audio": [".mp3", ".wav", ".ogg", ".flac"],
    }


def has_media_extension(path: str, kinds: Iterable[str] = ("image",)) -> bool:
    """Whether a file name ends like a media file of the given kinds.

    ``kinds`` are keys of get_supported_extensions(). Check the resolved path, so a
    link named ``x.png`` that points at another kind of file is refused.
    """
    extensions = get_supported_extensions()
    wanted = {e for kind in kinds for e in extensions.get(kind, [])}
    return os.path.splitext(path)[1].lower() in wanted


def resolve_media(
    path: Any, folders: Sequence[AllowedFolder], kinds: Iterable[str] = ("image",)
) -> Optional[str]:
    """The real path of a media file inside an allowed folder, else None."""
    real = resolve_in(path, folders)
    return real if real and has_media_extension(real, kinds) else None


def list_subdirectories(
    path: str, folders: Sequence[AllowedFolder], limit: int = 50
) -> List[str]:
    """Folder paths that complete what was typed, inside the allowed folders only.

    With a separator at the end these are the folders in ``path``; otherwise the ones
    next to it whose name starts with the last part. Empty for any other place, which
    is then not looked at.
    """
    if path.endswith(os.sep) or (os.name == "nt" and path.endswith("/")):
        parent, prefix = path, ""
    else:
        parent, prefix = os.path.split(path)
    real_parent = resolve_in(parent, folders)
    if real_parent is None or not os.path.isdir(real_parent):
        return []

    names = []
    for name in os.listdir(real_parent):
        entry = os.path.join(real_parent, name)
        if (
            name.lower().startswith(prefix.lower())
            and not leads_outside(entry, folders)
            and os.path.isdir(entry)
        ):
            names.append(name)
    names.sort(key=str.lower)
    return [os.path.join(parent, name) for name in names[:limit]]


def load_image_from_path(path: str) -> Tuple[torch.Tensor, Dict[str, Any]]:
    """
    Load an image from the given path and convert it to a tensor.

    Args:
        path: Path to the image file

    Returns:
        Tuple of (image tensor, metadata dict)
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"File not found: {path}")

    with Image.open(path) as img:
        # Convert to appropriate format
        if "A" in img.getbands():
            img_out = img.convert("RGBA")
        else:
            img_out = img.convert("RGB")

        # Convert to tensor
        img_array = np.array(img_out).astype(np.float32) / 255.0
        image_tensor = torch.from_numpy(img_array)[None,]

        # Collect metadata
        metadata = {
            "filename": os.path.basename(path),
            "width": img.width,
            "height": img.height,
            "mode": img.mode,
            "format": img.format,
        }

        # Check for embedded metadata
        if "parameters" in img.info:
            metadata["parameters"] = img.info["parameters"]
        if "prompt" in img.info:
            try:
                metadata["prompt"] = json.loads(img.info["prompt"])
            except (json.JSONDecodeError, TypeError):
                metadata["prompt"] = img.info["prompt"]
        if "workflow" in img.info:
            try:
                metadata["workflow"] = json.loads(img.info["workflow"])
            except (json.JSONDecodeError, TypeError):
                metadata["workflow"] = img.info["workflow"]

    return image_tensor, metadata


def _media_type(name: str, show_videos: bool, show_audio: bool) -> Optional[str]:
    """image, video or audio for a file the gallery shows, else None."""
    shown = {"image": True, "video": show_videos, "audio": show_audio}
    for kind, is_shown in shown.items():
        if is_shown and has_media_extension(name, (kind,)):
            return kind
    return None


def _sort_items(items: List[Dict[str, Any]], sort_by: str, sort_order: str) -> None:
    """Sort by name, date or size, with the folders first."""
    keys: Dict[str, Callable[[Dict[str, Any]], Any]] = {
        "date": lambda item: item["mtime"],
        "size": lambda item: item["size"],
    }
    key = keys.get(sort_by, lambda item: item["name"].lower())
    items.sort(key=key, reverse=sort_order == "desc")
    items.sort(key=lambda item: item["type"] != "dir")


def scan_directory(
    directory: str,
    show_videos: bool = False,
    show_audio: bool = False,
    sort_by: str = "name",
    sort_order: str = "asc",
    hide_dot_folders: bool = True,
    folders: Sequence[AllowedFolder] = (),
) -> List[Dict[str, Any]]:
    """
    List a directory's folders and supported media files.

    Args:
        directory: Directory path to scan
        show_videos: Include video files
        show_audio: Include audio files
        sort_by: Sort criteria ('name', 'date', 'size')
        sort_order: Sort order ('asc', 'desc')
        hide_dot_folders: Hide folders starting with a dot
        folders: The allowed folders; a link out of all of them is left out

    Returns:
        List of file information dictionaries
    """
    if not os.path.isdir(directory):
        raise NotADirectoryError(f"Not a directory: {directory}")

    items = []
    for name in os.listdir(directory):
        if hide_dot_folders and name.startswith("."):
            continue
        full_path = os.path.join(directory, name)
        if leads_outside(full_path, folders):
            continue
        try:
            info = os.stat(full_path)
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode):
            item_type: Optional[str] = "dir"
        else:
            item_type = _media_type(name, show_videos, show_audio)
        if item_type:
            items.append(
                {
                    "path": full_path,
                    "name": name,
                    "mtime": info.st_mtime,
                    "size": info.st_size,
                    "type": item_type,
                }
            )

    _sort_items(items, sort_by, sort_order)
    return items


def create_empty_tensor() -> torch.Tensor:
    """Create an empty tensor for when no image is selected."""
    return torch.zeros(1, 1, 1, 4)


def load_ref_image(path: str) -> torch.Tensor:
    """Load a photo as a [1, H, W, 3] float32 RGB tensor with EXIF orientation applied."""
    with Image.open(path) as img:
        img_rgb = ImageOps.exif_transpose(img).convert("RGB")
        img_array = np.array(img_rgb).astype(np.float32) / 255.0
    return torch.from_numpy(img_array)[None,]


def match_refs_to_first(images: List[torch.Tensor]) -> List[torch.Tensor]:
    """Scale every image to cover the first image's size, then center-crop to it."""
    if not images:
        return []

    canvas_h, canvas_w = images[0].shape[1:3]
    matched = [images[0]]
    for image in images[1:]:
        h, w = image.shape[1:3]
        if (h, w) == (canvas_h, canvas_w):
            matched.append(image)
            continue

        scale = max(canvas_h / h, canvas_w / w)
        new_h = max(canvas_h, math.ceil(h * scale))
        new_w = max(canvas_w, math.ceil(w * scale))
        resized = F.interpolate(
            image.movedim(-1, 1),
            size=(new_h, new_w),
            mode="bicubic",
            antialias=True,
            align_corners=False,
        ).clamp(0.0, 1.0)
        top = (new_h - canvas_h) // 2
        left = (new_w - canvas_w) // 2
        cropped = resized[:, :, top : top + canvas_h, left : left + canvas_w]
        matched.append(cropped.movedim(1, -1).contiguous())
    return matched
