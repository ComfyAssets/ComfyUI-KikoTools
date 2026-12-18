"""Which folders KikoTools may read, decided in one place.

ComfyUI's input and output folders are always allowed. The person who runs ComfyUI
allows more in ``<user folder>/kikotools/allowed_folders.txt``, one folder per line.
No route and no node input can add a folder.

``resolve_allowed`` answers for a path that came with a request or a workflow. It
looks at the text first, so a path outside every allowed folder is refused without
touching the disk, and then follows links and checks where the path really is.
"""

import logging
import os
import stat
from typing import Any, List, NamedTuple, Optional, Sequence, Set, Tuple

from .allowed_folders_file import (
    SETTINGS_LABEL,
    count_waiting,
    parse_lines,
    read_settings,
    settings_path,
)
from .path_text import (
    clean_local_path,
    is_device_path,
    is_inside_text,
    is_network_path,
)

logger = logging.getLogger(__name__)

NOT_ALLOWED = (
    "This folder is not allowed. The person who runs ComfyUI can allow it: add the "
    f"folder to {SETTINGS_LABEL} and try again."
)
DRIVE_REMOTE = 4  # GetDriveTypeW: a mapped network drive
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class FolderNotAllowedError(ValueError):
    """A path outside every allowed folder; the message says how to allow one."""

    def __init__(self, message: str = NOT_ALLOWED):
        super().__init__(message)


class AllowedFolder(NamedTuple):
    """A folder as it was written and where it really is."""

    path: str
    resolved: str


# What was already logged about the settings file, so each problem is said once.
_warned: Set[Tuple[str, str]] = set()


def _warn_once(line: str, reason: str) -> None:
    if (line, reason) not in _warned:
        _warned.add((line, reason))
        logger.warning('[KikoTools] Folder "%s" is not used: %s', line, reason)


def is_remote_drive(path: str) -> bool:
    """Windows: whether the path is on a mapped network drive. False elsewhere."""
    if os.name != "nt":
        return False
    drive = os.path.splitdrive(path)[0]
    if len(drive) != 2:
        return False
    try:
        import ctypes

        windll = getattr(ctypes, "windll")
        return bool(windll.kernel32.GetDriveTypeW(drive + "\\") == DRIVE_REMOTE)
    except (AttributeError, OSError):
        return False


def is_too_broad(path: str) -> bool:
    """A whole drive, the home folder, or a folder that holds the home folder."""
    if os.path.dirname(path) == path:
        return True
    home = os.path.expanduser("~")
    return is_inside_text(home, path) or is_inside_text(os.path.realpath(home), path)


def _usable(line: str, listed: bool) -> Optional[AllowedFolder]:
    """The folder a setting names, or None (logged once) when it cannot be used."""
    spelled = clean_local_path(line)
    if spelled is None:
        _warn_once(line, "it is not the full path of a folder on this computer")
        return None
    if is_remote_drive(spelled):
        _warn_once(line, "it is on a network drive")
        return None
    if not os.path.isdir(spelled):
        _warn_once(line, "there is no such folder")
        return None
    resolved = os.path.realpath(spelled)
    if is_network_path(resolved) or is_device_path(resolved):
        _warn_once(line, "it leads to a network share")
        return None
    if listed and (is_too_broad(spelled) or is_too_broad(resolved)):
        _warn_once(line, "a whole drive or home folder is too much; list one inside it")
        return None
    return AllowedFolder(spelled, resolved)


def _comfy_folder(getter: str) -> Optional[str]:
    """One of ComfyUI's own folders as an absolute path, or None outside ComfyUI."""
    try:
        import folder_paths

        value = getattr(folder_paths, getter)()
    except Exception:  # no ComfyUI, or a host without this folder
        return None
    return os.path.abspath(value) if isinstance(value, str) and value else None


def comfy_input_folder() -> Optional[str]:
    """ComfyUI's input folder, or None outside ComfyUI."""
    return _comfy_folder("get_input_directory")


def _writable_by_requests(path: str) -> bool:
    """Whether the settings file is where ComfyUI itself saves files for requests."""
    real = os.path.realpath(path)
    for getter in (
        "get_input_directory",
        "get_output_directory",
        "get_temp_directory",
    ):
        folder = _comfy_folder(getter)
        if folder and is_inside_text(real, os.path.realpath(folder)):
            return True
    return False


def _settings_text() -> str:
    """The settings file's text, or "" when there is none or it cannot be trusted."""
    path = settings_path()
    if path is None:
        return ""
    if _writable_by_requests(path):
        _warn_once(
            path,
            "this settings file is inside ComfyUI's input, output or temp folder, "
            "where a request can save files. Start ComfyUI with a --user-directory "
            "outside those folders",
        )
        return ""
    return read_settings(path)


def allowed_folders() -> Tuple[AllowedFolder, ...]:
    """Every usable allowed folder: ComfyUI's input and output, then the listed ones."""
    own = [_comfy_folder(g) for g in ("get_input_directory", "get_output_directory")]
    candidates = [_usable(path, listed=False) for path in own if path]
    candidates += [_usable(line, listed=True) for line in parse_lines(_settings_text())]
    found: List[AllowedFolder] = []
    for folder in candidates:
        if folder is not None and folder not in found:
            found.append(folder)
    return tuple(found)


def waiting_folder_count() -> int:
    """How many folders an older version saved that nobody has allowed or removed."""
    return count_waiting(_settings_text())


def resolve_in(path: Any, folders: Sequence[AllowedFolder]) -> Optional[str]:
    """The real path when it is inside one of the folders, else None.

    Open the returned path, not the one that was asked for: a link changed after
    this check then no longer matters. Nothing on disk is touched unless the path
    is spelled inside one of the folders.
    """
    spelled = clean_local_path(path)
    if spelled is None:
        return None
    if not any(is_inside_text(spelled, root) for folder in folders for root in folder):
        return None
    return resolve_spelled(spelled, folders)


def resolve_spelled(spelled: str, folders: Sequence[AllowedFolder]) -> Optional[str]:
    """Follow links in a path whose text was already checked, and check again."""
    try:
        real = os.path.realpath(spelled)
    except (OSError, ValueError):
        return None
    if any(is_inside_text(real, folder.resolved) for folder in folders):
        return real
    return None


def resolve_allowed(path: Any) -> Optional[str]:
    """The real path when it is inside an allowed folder, else None."""
    return resolve_in(path, allowed_folders())


def is_link(path: str) -> bool:
    """Whether the last part of a path is a link or a Windows junction."""
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & FILE_ATTRIBUTE_REPARSE_POINT)


def leads_outside(path: str, folders: Sequence[AllowedFolder]) -> bool:
    """Whether an entry found inside the folders is a link out of all of them."""
    return is_link(path) and resolve_spelled(path, folders) is None
