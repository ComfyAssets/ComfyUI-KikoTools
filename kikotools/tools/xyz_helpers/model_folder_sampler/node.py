"""Kiko Model Folder Sampler node for ComfyUI."""

import hashlib
import importlib
import json
import os
from typing import Any, Dict, List, Optional, Tuple

from ....base.base_node import ComfyAssetsBaseNode
from ...model_settings.civitai_cache import cache_stamp
from ...model_settings.node import overrides_path
from .inputs import optional_inputs, required_inputs
from .logic import Listing, Settings, list_models, plan_models, settings_report
from .sampling import PROMPTS, SampleInputs, SkipLayers, render_models

NO_LORA = "None"


def lora_path(lora_name: Optional[str]) -> Optional[str]:
    """The LoRA's file, or None for "None"."""
    if not lora_name or lora_name == NO_LORA:
        return None
    import folder_paths

    return folder_paths.get_full_path_or_raise("loras", lora_name)


def unconnected(prompt: int) -> Any:
    """What images_N and labels_N give when positive_N is not connected.

    ComfyUI's ExecutionBlocker: a node that gets it fails with this message.
    """
    graph_utils = importlib.import_module("comfy_execution.graph_utils")
    return graph_utils.ExecutionBlocker(
        f"positive_{prompt} is not connected; connect it to use images_{prompt}"
    )


def _stamp(path: Optional[str]) -> Optional[Tuple[int, int]]:
    """(size, st_mtime_ns) of a file, or None when there is none."""
    if not path:
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_size, stat.st_mtime_ns)


def _linked_lora_stamp() -> List[Any]:
    """Every registered LoRA with its file stamp, for a linked lora_name.

    The upstream selector can pick any of them, so a replaced file must
    change the stamp; between edits it stays the same.
    """
    try:
        import folder_paths
    except ImportError:
        return []
    names = sorted(folder_paths.get_filename_list("loras"))
    return [[name, _stamp(folder_paths.get_full_path("loras", name))] for name in names]


def _lora_stamp(lora_name: Any) -> Any:
    if lora_name is None:
        return _linked_lora_stamp()
    if not isinstance(lora_name, str) or lora_name == NO_LORA:
        return lora_name
    import folder_paths

    return [lora_name, _stamp(folder_paths.get_full_path("loras", lora_name))]


def _listing(folder: str, include: Optional[str], exclude: Optional[str]) -> Listing:
    listing = list_models(folder, include or "", exclude or "")
    if not listing.models:
        raise ValueError(
            f"No diffusion models (.safetensors) found in '{folder}' "
            "after the include and exclude patterns"
        )
    return listing


def _per_prompt(positives: List[Any], images: List[Any], labels: str) -> List[Any]:
    """images_N and labels_N for each prompt, blocked when it is not connected."""
    outputs: List[Any] = []
    for number, (positive, batch) in enumerate(zip(positives, images), start=1):
        if positive is None:
            outputs += [unconnected(number)] * 2
        else:
            outputs += [batch, labels]
    return outputs


class KikoModelFolderSamplerNode(ComfyAssetsBaseNode):
    """Render every diffusion model of a folder with up to four prompts."""

    @classmethod
    def INPUT_TYPES(cls):
        """Define the input types for the ComfyUI node."""
        return {"required": required_inputs(), "optional": optional_inputs()}

    RETURN_TYPES = ("IMAGE", "STRING") * PROMPTS + ("INT", "STRING")
    RETURN_NAMES = tuple(
        name for n in range(1, PROMPTS + 1) for name in (f"images_{n}", f"labels_{n}")
    ) + ("count", "settings")
    OUTPUT_TOOLTIPS = tuple(
        tip
        for n in range(1, PROMPTS + 1)
        for tip in (
            f"One image per model for positive_{n}, in folder order. When "
            f"positive_{n} is not connected, a node that uses this fails with "
            f"'positive_{n} is not connected'",
            f"One label per line for images_{n}: the model and its settings",
        )
    ) + (
        "Number of models",
        "For each model the settings it got and where they came from, then the "
        "files that were skipped",
    )
    FUNCTION = "sample"
    CATEGORY = "🫶 ComfyAssets/🧰 xyz-helpers"
    DESCRIPTION = (
        "Loads every diffusion model in a folder in turn, samples each connected "
        "prompt with that model's recommended settings and unloads it before the "
        "next, so memory holds one model at a time."
    )

    def sample(
        self,
        vae: Any,
        positive_1: Any,
        negative: Any,
        latent: Dict[str, Any],
        seed: int,
        folder: str,
        weight_dtype: str,
        lora_name: str,
        lora_strength: float,
        steps: int,
        cfg: float,
        sampler_name: str,
        scheduler: str,
        denoise: float,
        use_model_settings: bool,
        positive_2: Any = None,
        positive_3: Any = None,
        positive_4: Any = None,
        include_pattern: str = "",
        exclude_pattern: str = "",
        slg_single_layers: str = "",
        slg_double_layers: str = "",
        slg_start: float = 0.0,
        slg_end: float = 1.0,
        label_prefix: str = "",
    ) -> Tuple[Any, ...]:
        """Render every model and return images and labels per prompt, count, settings."""
        listing = _listing(folder, include_pattern, exclude_pattern)
        fallbacks = Settings(steps, cfg, sampler_name, scheduler)
        plans = plan_models(
            listing.models, fallbacks, use_model_settings, label_prefix or ""
        )
        positives = [positive_1, positive_2, positive_3, positive_4]
        inputs = SampleInputs(
            vae,
            positives,
            negative,
            latent,
            seed,
            denoise,
            weight_dtype,
            lora_path(lora_name),
            lora_strength,
            SkipLayers(
                slg_single_layers or "", slg_double_layers or "", slg_start, slg_end
            ),
        )
        self.log_info(f"Rendering {len(plans)} models from {folder}")
        images = render_models(plans, inputs)
        labels = "\n".join(plan.label for plan in plans)
        report = settings_report(plans, listing.skipped)
        return (*_per_prompt(positives, images, labels), len(plans), report)

    @classmethod
    def IS_CHANGED(cls, folder: Optional[str] = "", **kwargs):
        """
        Run again when the models in the folder, the LoRA, the override file or
        the cached Civitai answers for these models change, not only the inputs.

        ComfyUI passes None for a linked input here. A linked folder, or one
        that cannot be listed, gives NaN, which never equals itself, so the
        node runs (and sample() reports the error). A linked pattern counts as
        no filter, so the stamp covers every file the run could match; a
        change upstream reruns the node through its ancestry. A linked LoRA
        counts every registered LoRA file, since any of them could arrive.
        Files are compared by size and st_mtime_ns. Sidecar edits alone are
        not noticed.
        """
        if folder is None:
            return float("nan")
        include = kwargs.get("include_pattern") or ""
        exclude = kwargs.get("exclude_pattern") or ""
        try:
            listing = list_models(str(folder), include, exclude)
        except Exception:  # noqa: BLE001 - sample() tells the user
            return float("nan")
        files = [*listing.models, *listing.skipped]
        uses_settings = kwargs.get("use_model_settings") is not False
        models = [file.path for file in listing.models] if uses_settings else []
        payload = json.dumps(
            {
                "folder": str(folder),
                "files": [[file.name, _stamp(file.path)] for file in files],
                "lora": _lora_stamp(kwargs.get("lora_name")),
                "overrides": _stamp(overrides_path()),
                "civitai": cache_stamp(models),
            }
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
