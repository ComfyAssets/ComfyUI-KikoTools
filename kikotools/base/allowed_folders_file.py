"""The settings file behind ``allowed_folders``: where it is, its text, its first copy.

Only the person who runs ComfyUI edits the list. KikoTools writes the file twice at
most: to create it with an explanation, and once to note the folders that an older
version saved, commented out so that they allow nothing.
"""

import logging
import os
from typing import Any, Iterable, List, Optional, Tuple

from .path_text import is_absolute, is_network_path

logger = logging.getLogger(__name__)

SETTINGS_FOLDER = "kikotools"
SETTINGS_NAME = "allowed_folders.txt"
# What the node and the docs call it. The real place can differ (--user-directory),
# and the console names that one.
SETTINGS_LABEL = f"ComfyUI/user/{SETTINGS_FOLDER}/{SETTINGS_NAME}"
MAX_OLD_FOLDERS = 200
MAX_OLD_LENGTH = 1024

TEMPLATE = r"""# Folders KikoTools may read, besides ComfyUI's input and output folders.
#
# Write one folder per line, as a full path and without a # in front. Folders inside
# a listed folder are included. Save this file as UTF-8; a change works right away.
#
# Anyone who can open this ComfyUI can see the pictures, videos, sound, prompt files
# and models in these folders, so list only what you want to share with them.
#
# Not accepted: a whole drive, your home folder itself, network shares and mapped
# network drives.
#
# Examples:
#   /home/me/datasets
#   /mnt/photos/training
#   D:\Datasets
#   D:\My Pictures\training
"""
OLD_HEADING = "# === Folders saved by an older version ==="
OLD_NOTE = """\
# These folders were saved in the Local Image Loader. Folders are now allowed in this
# file instead, so KikoTools does not read them until you allow them again: check that
# you know the folder, then delete the # in front of it. Delete the lines you do not
# need; the notice in the Local Image Loader goes away with the last one.
"""

_cache: Optional[Tuple[Tuple[str, int, int], str]] = None


def settings_path() -> Optional[str]:
    """Where the settings file belongs, or None when ComfyUI has no user folder."""
    try:
        import folder_paths

        user = folder_paths.get_user_directory()
    except Exception:  # no ComfyUI, or one without a user folder
        return None
    if not isinstance(user, str) or not user:
        return None
    return os.path.join(os.path.abspath(user), SETTINGS_FOLDER, SETTINGS_NAME)


def read_settings(path: str) -> str:
    """The file's text, read again when it changed; "" when missing or unreadable."""
    global _cache
    try:
        info = os.stat(path)
        key = (path, info.st_mtime_ns, info.st_size)
        if _cache is not None and _cache[0] == key:
            return _cache[1]
        with open(path, encoding="utf-8-sig") as file:
            text = file.read()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("[KikoTools] Cannot read %s, save it as UTF-8: %s", path, error)
        return ""
    _cache = (key, text)
    return text


def parse_lines(text: str) -> List[str]:
    """The folders listed: no comments, no blank lines, no quotes around them."""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if len(line) >= 2 and line[0] == line[-1] and line[0] in "\"'":
            line = line[1:-1].strip()
        if line:
            lines.append(line)
    return lines


def _old_folders(text: str) -> List[str]:
    """The commented-out folders below the heading for older versions."""
    _, heading, below = text.partition(OLD_HEADING)
    if not heading:
        return []
    comments = [
        line.strip().lstrip("#").strip()
        for line in below.splitlines()
        if line.strip().startswith("#")
    ]
    return [entry for entry in comments if _looks_absolute(entry)]


def _looks_absolute(entry: str) -> bool:
    return (
        is_absolute(entry, windows=False)
        or is_absolute(entry, windows=True)
        or is_network_path(entry)
    )


def count_waiting(text: str) -> int:
    """How many folders of an older version are still commented out."""
    return len(_old_folders(text))


def _safe_entries(old: Iterable[Any], text: str) -> List[str]:
    """Old folders that fit on one comment line and are not in the file yet.

    A value with a line break or another control character is left out, because it
    would not stay a comment.
    """
    known = {*parse_lines(text), *_old_folders(text)}
    entries: List[str] = []
    for entry in old:
        if not isinstance(entry, str) or not entry.isprintable():
            continue
        entry = entry.strip()
        if len(entry) > MAX_OLD_LENGTH or not _looks_absolute(entry):
            continue
        if entry not in known:
            known.add(entry)
            entries.append(entry)
    return entries[:MAX_OLD_FOLDERS]


def prepare_settings(old: Iterable[Any] = ()) -> int:
    """Create the file when it is missing and note old folders in it, commented out.

    Returns how many old folders were added. Raises OSError when it cannot write.
    """
    path = settings_path()
    if path is None:
        return 0
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as file:
            file.write(TEMPLATE)
        logger.info("[KikoTools] Created %s: list folders to allow in it", path)
    except FileExistsError:
        pass
    old = list(old)
    if not old:
        return 0
    with open(path, encoding="utf-8-sig") as file:
        text = file.read()
    entries = _safe_entries(old, text)
    if not entries:
        return 0
    note = "" if OLD_HEADING in text else f"\n{OLD_HEADING}\n{OLD_NOTE}"
    lines = "".join(f"# {entry}\n" for entry in entries)
    start = "" if text.endswith("\n") else "\n"
    with open(path, "a", encoding="utf-8") as file:
        file.write(f"{start}{note}{lines}")
    logger.warning(
        "[KikoTools] %d folder(s) saved by an older version are no longer read. "
        "To allow them again, edit %s",
        len(entries),
        path,
    )
    return len(entries)
