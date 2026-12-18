"""What a path says, from its text alone.

Nothing in this module touches a disk, so every check here can run before the first
filesystem call. ``windows`` picks the rules (the running system's by default), which
keeps the Windows rules testable on every system. Parts are adapted from
ComfyUI-PromptManager (MIT, ComfyAssets).
"""

import ntpath
import os
import posixpath
import re
from types import ModuleType
from typing import Any, Optional

SEPARATORS = ("\\", "/")
# Windows device names, with the superscript digits and console names it also
# reserves. Spaces before the first extension still name the device ("NUL .txt").
_RESERVED = re.compile(
    r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]"
    r"|lpt[0-9\u00b9\u00b2\u00b3]) *(\..*)?$",
    re.IGNORECASE,
)


def _rules(windows: Optional[bool]) -> ModuleType:
    use_windows = os.name == "nt" if windows is None else windows
    return ntpath if use_windows else posixpath


def is_network_path(path: str) -> bool:
    """A network share spelling, in either slash direction, on every system."""
    folded = path.replace("/", "\\").upper()
    if folded.startswith(("\\\\?\\UNC\\", "\\\\.\\UNC\\")):
        return True
    return folded.startswith("\\\\") and not is_device_path(path)


def is_device_path(path: str) -> bool:
    r"""The ``\\?\`` , ``\\.\`` and ``\??\`` prefixes, in either slash direction."""
    folded = path.replace("/", "\\")
    return folded.startswith(("\\\\?\\", "\\\\.\\", "\\??\\"))


def is_device_name(name: str) -> bool:
    """Whether one path component names a Windows device, such as ``con.txt``."""
    return bool(_RESERVED.match(name))


def is_absolute(path: str, windows: Optional[bool] = None) -> bool:
    r"""Absolute, with a drive on Windows: ``\x`` depends on the current drive."""
    rules = _rules(windows)
    if rules is posixpath:
        return posixpath.isabs(path)
    drive, rest = ntpath.splitdrive(path)
    return bool(drive) and rest.startswith(SEPARATORS)


def _has_odd_component(path: str) -> bool:
    """A part Windows would not read as the plain name it looks like."""
    parts = ntpath.splitdrive(path)[1].replace("/", "\\").split("\\")
    return any(
        ":" in part or part.endswith((".", " ")) or is_device_name(part)
        for part in parts
        if part
    )


def clean_local_path(path: Any, windows: Optional[bool] = None) -> Optional[str]:
    """The normalized spelling of an absolute local path, or None for anything else."""
    if not isinstance(path, str) or not path or "\0" in path:
        return None
    if is_network_path(path) or is_device_path(path):
        return None
    if not is_absolute(path, windows):
        return None
    rules = _rules(windows)
    cleaned = str(rules.normpath(path))
    if rules is ntpath and _has_odd_component(cleaned):
        return None
    return cleaned


def _folded(rules: ModuleType, path: str) -> str:
    """A path ready to compare. A bare share gets the separator a drive root has."""
    folded = str(rules.normcase(rules.normpath(path)))
    drive, rest = rules.splitdrive(folded)
    return folded + "\\" if drive.startswith("\\\\") and not rest else folded


def is_inside_text(path: str, root: str, windows: Optional[bool] = None) -> bool:
    """Whether a path is spelled as the root or as something below it."""
    rules = _rules(windows)
    folded_root = _folded(rules, root)
    try:
        return bool(
            rules.commonpath([_folded(rules, path), folded_root]) == folded_root
        )
    except ValueError:  # another drive, or absolute against relative
        return False


def join_inside(root: str, name: Any, windows: Optional[bool] = None) -> Optional[str]:
    """Join a relative name below a root, or None when it would leave the root.

    The root is the operator's own setting, so it may be on a network share; the
    name may not choose another place in any spelling.
    """
    if not isinstance(name, str) or not name or "\0" in name:
        return None
    if is_network_path(name) or is_device_path(name):
        return None
    rules = _rules(windows)
    if rules.splitdrive(name)[0] or name.startswith("/"):
        return None
    if rules is ntpath and name.startswith("\\"):
        return None
    joined = str(rules.normpath(rules.join(root, name)))
    if not is_inside_text(joined, root, windows):
        return None
    below = joined[len(rules.normpath(root)) :]
    if rules is ntpath and _has_odd_component(below):
        return None
    return joined
