"""Scan ComfyUI model folders (loras, checkpoints, ...) for .safetensors files."""

import logging
import os
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

from .allowed_folders import (
    AllowedFolder,
    FolderNotAllowedError,
    allowed_folders,
    leads_outside,
    resolve_in,
    resolve_spelled,
)
from .path_text import is_absolute, is_device_path, is_network_path, join_inside

logger = logging.getLogger(__name__)


def get_model_roots(folder_key: str) -> List[str]:
    """Return every configured root directory for a folder_paths key."""
    try:
        import folder_paths

        entry = folder_paths.folder_names_and_paths.get(folder_key)
        return list(entry[0]) if entry else []
    except (ImportError, AttributeError, IndexError, TypeError):
        return []


def registered_folders(folder_key: str) -> List[AllowedFolder]:
    """The model folders of one kind, as ComfyUI was configured with them.

    They may be links or network folders: they are the operator's own setting.
    """
    roots = [os.path.abspath(root) for root in get_model_roots(folder_key)]
    return [AllowedFolder(root, os.path.realpath(root)) for root in roots]


def is_within(path: str, root: str) -> bool:
    """True if realpath `path` equals or is inside realpath `root`."""
    try:
        real_path, real_root = os.path.realpath(path), os.path.realpath(root)
        return os.path.commonpath([real_path, real_root]) == real_root
    except ValueError:  # different drives or mixed absolute/relative
        return False


class ScanTarget(NamedTuple):
    """A checked folder to scan for models."""

    directory: str
    # The model root it is in, or None for a folder outside every root.
    base: Optional[str]


def names_a_place(path: str) -> bool:
    """Whether a folder setting says where it is, instead of naming a subfolder."""
    return is_absolute(path) or is_network_path(path) or is_device_path(path)


def resolve_scan_targets(folder_path: str, folder_key: str) -> List[ScanTarget]:
    """
    Resolve a folder setting to the real folders to scan.

    A relative folder is looked up in every model root of this kind and may not
    leave it. An absolute one must be in such a root or in an allowed folder.

    Raises:
        FolderNotAllowedError: If an absolute folder is anywhere else. Nothing on
            disk is looked at in that case.
    """
    roots = registered_folders(folder_key)
    if names_a_place(folder_path):
        real = resolve_in(folder_path, [*roots, *allowed_folders()])
        if real is None:
            raise FolderNotAllowedError()
        base = next((r.resolved for r in roots if is_within(real, r.resolved)), None)
        return [ScanTarget(real, base)]

    targets = []
    for root in roots:
        candidate = join_inside(root.path, folder_path)
        real = resolve_spelled(candidate, [root]) if candidate else None
        if real is None:
            logger.warning(f"Folder escapes the {folder_key} directory: {folder_path}")
            continue
        targets.append(ScanTarget(real, root.resolved))
    return targets


def scan_model_entries(
    folder_path: str, folder_key: str, extensions: Tuple[str, ...] = (".safetensors",)
) -> List[Tuple[str, str]]:
    """Naturally sorted (relative_name, absolute_path) of the files with an extension.

    Only .safetensors files by default.
    """
    entries: Dict[str, str] = {}
    for directory, base in resolve_scan_targets(folder_path, folder_key):
        if not os.path.isdir(directory):
            continue
        # ComfyUI follows links in its model folders; an allowed folder only
        # covers what is in it.
        limits = None if base else [*registered_folders(folder_key), *allowed_folders()]
        for root, _, files in os.walk(directory):
            for file in files:
                full = os.path.join(root, file)
                if not file.endswith(extensions):
                    continue
                if limits is not None and leads_outside(full, limits):
                    continue
                rel = os.path.relpath(full, base or directory)
                entries.setdefault(rel.replace("\\", "/"), full)
    return [(name, entries[name]) for name in natural_sort(list(entries))]


def natural_sort(items: List[str]) -> List[str]:
    """Sort strings so embedded numbers compare numerically (v2 < v10)."""

    def natural_key(text):
        parts = []
        for part in re.split(r"(\d+)", text):
            if not part:
                continue
            parts.append((0, int(part)) if part.isdigit() else (1, part.lower()))
        return parts

    return sorted(items, key=natural_key)


def filter_by_pattern(
    names: List[str], include_pattern: str = "", exclude_pattern: str = ""
) -> List[str]:
    """Keep names matching include_pattern (if set) and not exclude_pattern (if set)."""
    filtered = list(names)
    if include_pattern:
        try:
            include_re = re.compile(include_pattern)
            filtered = [f for f in filtered if include_re.search(f)]
        except re.error as e:
            logger.error(f"Invalid include pattern: {e}")
    if exclude_pattern:
        try:
            exclude_re = re.compile(exclude_pattern)
            filtered = [f for f in filtered if not exclude_re.search(f)]
        except re.error as e:
            logger.error(f"Invalid exclude pattern: {e}")
    return filtered
