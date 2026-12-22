"""The lookup behind Kiko Model Hint: local sources first, then Civitai."""

import os
from typing import Any, Dict, List, Optional, Union

from ..model_settings.civitai_cache import (
    cached_civitai,
    read_answer,
    reduce_answer,
    write_answer,
)
from ..model_settings.logic import (
    Sidecar,
    Sources,
    find_values,
    locate_sidecar,
    sources_from_sidecar,
    usable,
)
from ..model_settings.model_hashes import record_hash, recorded_hash
from ..model_settings.node import (
    MODEL_EXTENSIONS,
    SAMPLERS,
    SCHEDULERS,
    civitai_sources,
    load_overrides,
    lora_manager_sidecar_root,
    model_override,
    model_paths,
    substitutions,
)
from .civitai_client import CivitaiError, fetch_by_hash
from .hashing import EMPTY_FILE, ModelHasher, Progress, sidecar_hash

NOT_ON_CIVITAI = "Civitai does not know this model file."
NO_SETTINGS = "Civitai knows this model, but names no settings for it."
EMPTY_MODEL = "This model file is empty."
SIDECAR_ORIGINS = {
    "description": "sidecar, description",
    "Civitai images": "sidecar, example images",
}

hasher = ModelHasher()


class ModelNotFoundError(ValueError):
    """The name is not a model file in a folder that may be read."""

    def __init__(self) -> None:
        super().__init__("This model is not in a model folder of this ComfyUI.")


def _files(model: str) -> List[str]:
    """The files a name stands for; only model files, so nothing else is hashed."""
    if not model.lower().endswith(MODEL_EXTENSIONS) or "\0" in model:
        raise ModelNotFoundError()
    paths = model_paths(model)
    if not paths:
        raise ModelNotFoundError()
    return paths


def _is_about(sidecar: Sidecar, path: str) -> bool:
    """Whether the sidecar names this file, by any spelling of its path."""
    try:
        return os.path.samefile(str(sidecar.data.get("file_path")), path)
    except (OSError, ValueError):  # it names a file that is gone, or none
        return False


def _find_sidecar(path: str, others: List[str]) -> Optional[Sidecar]:
    """The file's sidecar, but not one that names another file of the same name."""
    sidecar = locate_sidecar([path], lora_manager_sidecar_root())
    if sidecar is None or sidecar.model or _is_about(sidecar, path):
        return sidecar
    return None if any(_is_about(sidecar, other) for other in others) else sidecar


def _sidecar_sources(sidecar: Optional[Sidecar]) -> Sources:
    if sidecar is None:
        return []
    civitai = sidecar.data.get("civitai")
    data = {
        "civitai": reduce_answer(civitai if isinstance(civitai, dict) else {}),
        "modelDescription": reduce_answer(
            {"description": sidecar.data.get("modelDescription")}
        )["description"],
    }
    found = sources_from_sidecar(data, SAMPLERS, SCHEDULERS, keep_missing_sampler=True)
    return [(SIDECAR_ORIGINS[name], usable(values)) for name, values in found]


def _known_hash(
    path: str, sidecar: Optional[Sidecar], recheck: bool
) -> Union[str, Progress]:
    """The file's hash, or how far it is. A recheck does not trust a sidecar's."""
    known = recorded_hash(path)
    if known and (known.computed or not recheck):
        return known.sha256
    from_sidecar = None if recheck else sidecar_hash(sidecar, path)
    if from_sidecar:
        record_hash(path, os.stat(path), from_sidecar, computed=False)
        return from_sidecar
    return hasher.request(path)


def _ask_civitai(sha256: str) -> Optional[Dict[str, Any]]:
    """Civitai's answer, reduced and kept. None when it does not have the file."""
    answer = fetch_by_hash(sha256)
    write_answer(sha256, answer)
    return None if answer is None else reduce_answer(answer)


def _done(sources: Sources, overrides: dict, message: str = "") -> Dict[str, Any]:
    found = find_values(sources, SAMPLERS, SCHEDULERS, substitutions(overrides))
    settings = {field: value._asdict() for field, value in found.items()}
    return {"status": "done", "settings": settings, "message": message}


def _names_any(sources: Sources) -> bool:
    return any(found for _, found in sources)


def look_up(model: str, recheck: bool = False) -> Dict[str, Any]:
    """The suggested settings of a model, or how far its hash is.

    Civitai is asked when no local source and no kept answer names a value, or
    always with `recheck`. Its answer then comes before the sidecar's.

    Raises:
        ModelNotFoundError: If the name is no model that may be read.
        HashFailedError: If the file could not be hashed.
    """
    path, *others = _files(model)
    overrides = load_overrides()
    own: Sources = [("override file", usable(model_override(overrides, model)))]
    sidecar = _find_sidecar(path, others)
    local = _sidecar_sources(sidecar)
    known = own + local + civitai_sources(cached_civitai([path]))
    if not recheck and _names_any(known):
        return _done(known, overrides)

    sha256 = _known_hash(path, sidecar, recheck)
    if isinstance(sha256, Progress):
        return {"status": "hashing", **sha256._asdict()}
    if sha256 == EMPTY_FILE:
        return _done(known, overrides, EMPTY_MODEL)
    kept = None if recheck else read_answer(sha256)
    try:
        civitai = kept.civitai if kept else _ask_civitai(sha256)
    except CivitaiError as error:
        return _done(known, overrides, str(error))
    if civitai is None:
        return _done(own + local, overrides, NOT_ON_CIVITAI)
    online = civitai_sources(civitai)
    message = "" if _names_any(online) else NO_SETTINGS
    return _done(own + online + local, overrides, message)
