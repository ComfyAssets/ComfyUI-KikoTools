"""The SHA-256 of model files, kept so that each file is read once.

An entry counts only while the file has the size and time it was made for.
"""

import os
import re
import threading
from typing import Any, Dict, List, NamedTuple, Optional

from ...base.json_file import read_json, user_file, write_json

STORE = "model_hashes.json"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_lock = threading.Lock()


class ModelHash(NamedTuple):
    sha256: str
    # False when it was taken from a sidecar and not computed from the file.
    computed: bool


def is_sha256(text: Any) -> bool:
    """Whether a value is a SHA-256 in lower case hex, and nothing else."""
    return isinstance(text, str) and _SHA256.fullmatch(text) is not None


def _entries() -> Dict[str, Any]:
    path = user_file(STORE)
    files = (read_json(path) or {}).get("files") if path else None
    return files if isinstance(files, dict) else {}


def _matching(entry: Any, path: str) -> Optional[ModelHash]:
    """The hash in an entry, when the entry is about the file as it is now."""
    if not isinstance(entry, dict) or not is_sha256(entry.get("sha256")):
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    if (entry.get("size"), entry.get("mtime_ns")) != (stat.st_size, stat.st_mtime_ns):
        return None
    return ModelHash(entry["sha256"], entry.get("computed") is True)


def recorded_hash(path: str) -> Optional[ModelHash]:
    """The hash that is kept for a file, or None when there is none for it."""
    real = os.path.realpath(path)
    return _matching(_entries().get(real), real)


def recorded_paths() -> List[str]:
    """Every file that a hash was ever kept for."""
    return sorted(_entries())


def record_hash(path: str, stat: os.stat_result, sha256: str, computed: bool) -> None:
    """Keep a file's hash. `stat` is the file as it was when it was hashed."""
    store = user_file(STORE)
    if store is None:
        return
    entry = {
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": sha256,
        "computed": computed,
    }
    with _lock:
        files = {**_entries(), os.path.realpath(path): entry}
        write_json(store, {"version": 1, "files": files})
