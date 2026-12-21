"""Answers from Civitai about a model file, reduced to what the lookup reads.

Kiko Model Hint writes them. The nodes that run in a workflow only read them.
"""

import hashlib
import json
import re
import time
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

from ...base.json_file import read_json, user_file, write_json
from .logic import MAX_CFG, MAX_NAME, MAX_STEPS, number_in
from .model_hashes import is_sha256, recorded_hash, recorded_paths

FOLDER = "civitai_cache"
VERSION = 1
NOT_FOUND_SECONDS = 24 * 3600
MAX_TEXT = 200_000
MAX_IMAGES = 200
# Without "<" in the class this takes linear time on a text full of "<".
_TAG = re.compile(r"<[^<>]*>")


class Answer(NamedTuple):
    """What Civitai said: its reduced answer, or None when it has no such file."""

    civitai: Optional[Dict[str, Any]]


def _text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(_TAG.sub(" ", value[:MAX_TEXT]).replace("<", " ").split())


def _meta(image: Any) -> Dict[str, Any]:
    """The four settings of an example image, those that make sense."""
    meta = image.get("meta") if isinstance(image, dict) else None
    if not isinstance(meta, dict):
        return {}
    kept: Dict[str, Any] = {}
    steps = number_in(meta.get("steps"), 1, MAX_STEPS)
    if steps is not None and steps.is_integer():
        kept["steps"] = int(steps)
    cfg = number_in(meta.get("cfgScale"), 0, MAX_CFG)
    if cfg is not None:
        kept["cfgScale"] = cfg
    for name in ("sampler", "scheduler"):
        value = meta.get(name)
        if isinstance(value, str) and 0 < len(value) <= MAX_NAME:
            kept[name] = value
    return kept


def reduce_answer(answer: Dict[str, Any]) -> Dict[str, Any]:
    """The parts of a Civitai model version that sources_from_sidecar reads."""
    images = answer.get("images")
    metas = [_meta(i) for i in images[:MAX_IMAGES]] if isinstance(images, list) else []
    reduced: Dict[str, Any] = {
        "description": _text(answer.get("description")),
        "images": [{"meta": meta} for meta in metas if meta],
    }
    model = answer.get("model")
    about = _text(model.get("description")) if isinstance(model, dict) else ""
    if about:
        reduced["model"] = {"description": about}
    return reduced


def _path(sha256: str) -> Optional[str]:
    return user_file(FOLDER, f"{sha256}.json") if is_sha256(sha256) else None


def _is_recent(checked: Any) -> bool:
    if isinstance(checked, bool) or not isinstance(checked, (int, float)):
        return False
    return 0 <= time.time() - checked <= NOT_FOUND_SECONDS


def read_answer(sha256: str) -> Optional[Answer]:
    """The kept answer for a hash, or None when Civitai has to be asked."""
    path = _path(sha256)
    data = read_json(path) if path else None
    if data is None or data.get("version") != VERSION:
        return None
    civitai = data.get("civitai")
    if data.get("found") is True and isinstance(civitai, dict):
        return Answer(reduce_answer(civitai))
    if data.get("found") is False and _is_recent(data.get("checked")):
        return Answer(None)
    return None


def write_answer(sha256: str, answer: Optional[Dict[str, Any]]) -> None:
    """Keep an answer; None says that Civitai does not have the file."""
    path = _path(sha256)
    if path is None:
        return
    if answer is None:
        write_json(path, {"version": VERSION, "found": False, "checked": time.time()})
        return
    data = {"version": VERSION, "found": True, "civitai": reduce_answer(answer)}
    if read_json(path) != data:
        write_json(path, data)


def cached_civitai(paths: Iterable[str]) -> Optional[Dict[str, Any]]:
    """The kept answer for the first of these files that has one. Reads no model."""
    for path in paths:
        known = recorded_hash(path)
        answer = read_answer(known.sha256) if known else None
        if answer and answer.civitai is not None:
            return answer.civitai
    return None


def cache_stamp(paths: Optional[List[str]] = None) -> str:
    """Changes when these files (default: all) get other settings from the cache.

    A new hash or a "not found" does not change it, because neither brings any.
    """
    paths = recorded_paths() if paths is None else paths
    found = [[path, cached_civitai([path])] for path in paths]
    known = [entry for entry in found if entry[1] is not None]
    return hashlib.sha256(json.dumps(known).encode("utf-8")).hexdigest()
