"""Which LoRAs a Kiko LoRA Folder Sampler run renders, in which order, and labels."""

import hashlib
import os
import re
from typing import Callable, Dict, List, NamedTuple, Optional

from ....base.model_folders import filter_by_pattern, scan_model_entries

BASE_LABEL = "no LoRA"
# Training runs save every epoch at the same size, so after the size the first
# bytes (the safetensors header, which holds the step count) tell most apart.
HEAD_BYTES = 1 << 20
READ_CHUNK = 1 << 20
_TRAILING_NUMBER = re.compile(r"(\d+)$")


class LoraFile(NamedTuple):
    """A LoRA in the folder: its name in the loras root, and where it is."""

    name: str
    path: str


class Tile(NamedTuple):
    """One image of the output: its label and its LoRA, or None for the model."""

    label: str
    path: Optional[str]


def _stem(name: str) -> str:
    return os.path.splitext(os.path.basename(name))[0]


def trailing_number(name: str) -> Optional[int]:
    """The number at the end of the file stem, as in my-character-000012."""
    match = _TRAILING_NUMBER.search(_stem(name))
    return int(match.group(1)) if match else None


def label_for(name: str, prefix: str) -> str:
    """'<prefix> <number>' from the trailing number of the stem, else the stem."""
    number = trailing_number(name)
    label = _stem(name) if number is None else f"{prefix.strip()} {number}"
    return " ".join(label.split())


def every_nth(files: List[LoraFile], every: int) -> List[LoraFile]:
    """The Nth, 2Nth, ... file, and always the last one."""
    if every < 1:
        raise ValueError(f"every must be 1 or more, not {every}")
    picked = list(files[every - 1 :: every])
    if files and (not picked or picked[-1] != files[-1]):
        picked.append(files[-1])
    return picked


def _digest(path: str, limit: Optional[int] = None) -> str:
    """sha256 of a file, or of its first `limit` bytes."""
    digest = hashlib.sha256()
    left = limit
    with open(path, "rb") as handle:
        while left is None or left > 0:
            size = READ_CHUNK if left is None else min(READ_CHUNK, left)
            chunk = handle.read(size)
            if not chunk:
                break
            digest.update(chunk)
            if left is not None:
                left -= len(chunk)
    return digest.hexdigest()


def _split(
    group: List[int], files: List[LoraFile], key: Callable[[str], object]
) -> List[List[int]]:
    parts: Dict[object, List[int]] = {}
    for index in group:
        parts.setdefault(key(files[index].path), []).append(index)
    return [part for part in parts.values() if len(part) > 1]


def _identical_groups(files: List[LoraFile]) -> List[List[int]]:
    """Indices of byte-identical files, read only as far as it takes to tell."""
    keys: List[Callable[[str], object]] = [
        os.path.getsize,
        lambda path: _digest(path, HEAD_BYTES),
        _digest,
    ]
    groups = [list(range(len(files)))] if len(files) > 1 else []
    for key in keys:
        groups = [part for group in groups for part in _split(group, files, key)]
    return groups


def drop_duplicates(files: List[LoraFile]) -> List[LoraFile]:
    """
    Skip files that are byte-identical to another in the list.

    Trainers often save the final LoRA as a copy of the last epoch. Of each set
    of copies the first one with a trailing number is kept, else the first.
    """
    dropped = set()
    for group in _identical_groups(files):
        numbered = [i for i in group if trailing_number(files[i].name) is not None]
        keep = (numbered or group)[0]
        dropped.update(i for i in group if i != keep)
    return [file for index, file in enumerate(files) if index not in dropped]


def list_candidates(
    folder: str, include_pattern: str, exclude_pattern: str
) -> List[LoraFile]:
    """
    The .safetensors files of the folder in natural order, after the patterns.

    Raises:
        FolderNotAllowedError: For a folder outside the loras roots and the
            allowed folders. Nothing on disk is looked at in that case.
    """
    entries = scan_model_entries(folder, "loras")
    names = [name for name, _ in entries]
    keep = set(filter_by_pattern(names, include_pattern, exclude_pattern))
    return [LoraFile(name, path) for name, path in entries if name in keep]


def list_loras(
    folder: str, every: int, include_pattern: str, exclude_pattern: str
) -> List[LoraFile]:
    """The LoRAs to render: filtered, without copies, every Nth plus the last."""
    files = list_candidates(folder, include_pattern, exclude_pattern)
    return every_nth(drop_duplicates(files), every)


def plan_tiles(files: List[LoraFile], include_base: bool, prefix: str) -> List[Tile]:
    """The tiles in output order: the bare model first when asked, then the LoRAs."""
    tiles = [Tile(BASE_LABEL, None)] if include_base else []
    return tiles + [Tile(label_for(f.name, prefix), f.path) for f in files]
