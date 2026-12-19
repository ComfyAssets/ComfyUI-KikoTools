"""Which models a Kiko Model Folder Sampler run renders, with which settings."""

import os
import re
from typing import Any, Callable, Dict, List, NamedTuple, Tuple

from ....base.model_folders import filter_by_pattern, scan_model_entries
from ...model_settings.node import MODEL_EXTENSIONS, recommended_settings

FOLDER_KEY = "diffusion_models"
LOADED_EXTENSIONS = (".safetensors",)
SKIPPED_EXTENSIONS = tuple(e for e in MODEL_EXTENSIONS if e not in LOADED_EXTENSIONS)

Lookup = Callable[..., Tuple[Dict[str, Any], str]]


class ModelFile(NamedTuple):
    """A model in the folder: its name for labels, and where it is."""

    name: str
    path: str


class Listing(NamedTuple):
    """The models a run loads, and the model files of other formats it skips."""

    models: List[ModelFile]
    skipped: List[ModelFile]


class Settings(NamedTuple):
    """What KSampler gets for one model."""

    steps: int
    cfg: float
    sampler_name: str
    scheduler: str


class ModelPlan(NamedTuple):
    """One model of the run: its file, settings, label and where they came from."""

    file: ModelFile
    settings: Settings
    label: str
    info: str


def _filtered(
    folder: str, extensions: Tuple[str, ...], include: str, exclude: str
) -> List[Tuple[str, str]]:
    entries = scan_model_entries(folder, FOLDER_KEY, extensions)
    keep = set(filter_by_pattern([name for name, _ in entries], include, exclude))
    return [(name, path) for name, path in entries if name in keep]


def _check_pattern(field: str, pattern: str) -> None:
    """Raise if the pattern is not a valid regex, instead of not filtering."""
    if not pattern:
        return
    try:
        re.compile(pattern)
    except re.error as error:
        raise ValueError(
            f"{field} '{pattern}' is not a valid regex: {error}"
        ) from error


def list_models(folder: str, include_pattern: str, exclude_pattern: str) -> Listing:
    """
    The .safetensors models of the folder in natural order, after the patterns.

    Model files of other formats (gguf, ckpt, ...) that pass the patterns are
    listed as skipped.

    Raises:
        ValueError: For a pattern that is not a valid regex, naming its field.
            Checked first: a broken filter would otherwise select every model.
        FolderNotAllowedError: For a folder outside the diffusion_models roots
            and the allowed folders. Nothing on disk is looked at in that case.
    """
    _check_pattern("include_pattern", include_pattern)
    _check_pattern("exclude_pattern", exclude_pattern)
    models = _filtered(folder, LOADED_EXTENSIONS, include_pattern, exclude_pattern)
    skipped = _filtered(folder, SKIPPED_EXTENSIONS, include_pattern, exclude_pattern)
    return Listing(
        [ModelFile(name, path) for name, path in models],
        [ModelFile(name, path) for name, path in skipped],
    )


def stem(name: str) -> str:
    """The file name without its folder and extension."""
    return os.path.splitext(os.path.basename(name))[0]


def format_cfg(cfg: float) -> str:
    """The cfg without trailing zeros: 1.0 is '1', 2.50 is '2.5'."""
    text = f"{round(float(cfg), 4):.4f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def label_for(name: str, prefix: str, settings: Settings) -> str:
    """'<prefix><stem> (<steps> steps, cfg <cfg>, <sampler>/<scheduler>)'."""
    return (
        f"{prefix}{stem(name)} ({settings.steps} steps, cfg "
        f"{format_cfg(settings.cfg)}, {settings.sampler_name}/{settings.scheduler})"
    )


def lookup_name(file: ModelFile) -> str:
    """
    The name to look the model's settings up by.

    The name relative to diffusion_models when ComfyUI finds this very file by
    it, so overrides written for a name match as they do in KikoModelSettings;
    else the full path (a model in an allowed folder outside the roots).
    """
    import folder_paths

    found = folder_paths.get_full_path(FOLDER_KEY, file.name)
    if found and os.path.realpath(found) == os.path.realpath(file.path):
        return file.name
    return file.path


def settings_for(
    file: ModelFile, fallbacks: Settings, use_model_settings: bool, lookup: Lookup
) -> Tuple[Settings, str]:
    """The model's recommended settings, or the fallbacks; and the lookup's info."""
    widgets = {
        "steps": fallbacks.steps,
        "cfg": fallbacks.cfg,
        "sampler": fallbacks.sampler_name,
        "scheduler": fallbacks.scheduler,
    }
    use = {field: bool(use_model_settings) for field in widgets}
    values, info = lookup(lookup_name(file), widgets, use, label=file.name)
    settings = Settings(
        int(values["steps"]),
        float(values["cfg"]),
        str(values["sampler"]),
        str(values["scheduler"]),
    )
    return settings, info


def plan_models(
    models: List[ModelFile],
    fallbacks: Settings,
    use_model_settings: bool,
    prefix: str,
    lookup: Lookup = recommended_settings,
) -> List[ModelPlan]:
    """Every model with its settings and label, in folder order."""
    plans = []
    for file in models:
        settings, info = settings_for(file, fallbacks, use_model_settings, lookup)
        plans.append(
            ModelPlan(file, settings, label_for(file.name, prefix, settings), info)
        )
    return plans


def settings_report(plans: List[ModelPlan], skipped: List[ModelFile]) -> str:
    """One block per model (the lookup's info), then the skipped files."""
    blocks = [plan.info for plan in plans]
    if skipped:
        lines = "\n".join(f"  {file.name}" for file in skipped)
        blocks.append(f"Skipped (only .safetensors files are loaded):\n{lines}")
    return "\n\n".join(blocks)
