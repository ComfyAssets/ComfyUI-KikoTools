"""Kiko LoRA Folder Sampler node for ComfyUI."""

import hashlib
import json
import os
from typing import Any, Dict, Optional, Tuple

from ....base.base_node import ComfyAssetsBaseNode
from ...sampler_combo.logic import SAMPLERS, SCHEDULERS
from .logic import list_candidates, list_loras, plan_tiles
from .sampling import SampleSettings, render_tiles

MAX_SEED = 0xFFFFFFFFFFFFFFFF
FOLDER_TOOLTIP = (
    "Folder relative to models/loras, or the full path of a folder listed in "
    "ComfyUI/user/kikotools/allowed_folders.txt"
)


def _sampling_inputs() -> Dict[str, Tuple[Any, Dict[str, Any]]]:
    """The KSampler inputs, shared by every tile."""
    return {
        "model": ("MODEL", {"tooltip": "Base model; each LoRA goes on a copy"}),
        "vae": ("VAE", {"tooltip": "Decodes every tile"}),
        "positive": ("CONDITIONING", {"tooltip": "Positive prompt for every tile"}),
        "negative": ("CONDITIONING", {"tooltip": "Negative prompt for every tile"}),
        "latent": ("LATENT", {"tooltip": "Starting latent, batch size 1"}),
        "seed": (
            "INT",
            {
                "default": 0,
                "min": 0,
                "max": MAX_SEED,
                "control_after_generate": True,
                "tooltip": "Noise seed, the same for every tile",
            },
        ),
        "steps": (
            "INT",
            {"default": 20, "min": 1, "max": 10000, "tooltip": "Sampling steps"},
        ),
        "cfg": (
            "FLOAT",
            {
                "default": 8.0,
                "min": 0.0,
                "max": 100.0,
                "step": 0.1,
                "round": 0.01,
                "tooltip": "Classifier-free guidance scale",
            },
        ),
        "sampler_name": (SAMPLERS, {"tooltip": "Sampler, as in KSampler"}),
        "scheduler": (SCHEDULERS, {"tooltip": "Scheduler, as in KSampler"}),
        "denoise": (
            "FLOAT",
            {
                "default": 1.0,
                "min": 0.0,
                "max": 1.0,
                "step": 0.01,
                "tooltip": "Denoise amount, as in KSampler",
            },
        ),
    }


def _folder_inputs() -> Dict[str, Tuple[Any, Dict[str, Any]]]:
    return {
        "folder": (
            "STRING",
            {
                "default": "",
                "multiline": False,
                "dynamicPrompts": False,
                "tooltip": FOLDER_TOOLTIP,
            },
        ),
        "strength": (
            "FLOAT",
            {
                "default": 1.0,
                "min": -100.0,
                "max": 100.0,
                "step": 0.01,
                "tooltip": "Model strength of every LoRA (the text encoder is untouched)",
            },
        ),
        "every": (
            "INT",
            {
                "default": 1,
                "min": 1,
                "max": 10000,
                "tooltip": "Render every Nth LoRA (the Nth, 2Nth, ...); the last one "
                "is always rendered",
            },
        ),
        "include_base": (
            "BOOLEAN",
            {
                "default": True,
                "tooltip": "Start with a tile of the model without a LoRA",
            },
        ),
        "label_prefix": (
            "STRING",
            {
                "default": "epoch",
                "multiline": False,
                "dynamicPrompts": False,
                "tooltip": "Labels are '<prefix> <number>' from the number at the end "
                "of the file name (use 'step' for step-numbered files); a file "
                "without one is labelled with its name",
            },
        ),
    }


class KikoLoraFolderSamplerNode(ComfyAssetsBaseNode):
    """Render one image per LoRA of a folder, with the same seed and prompt."""

    @classmethod
    def INPUT_TYPES(cls):
        """Define the input types for the ComfyUI node."""
        return {
            "required": {**_sampling_inputs(), **_folder_inputs()},
            "optional": {
                "include_pattern": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "tooltip": "Regex the file name must match (empty = all)",
                    },
                ),
                "exclude_pattern": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "tooltip": "Regex of file names to skip (e.g. 'test|backup')",
                    },
                ),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "INT")
    RETURN_NAMES = ("images", "labels", "count")
    OUTPUT_TOOLTIPS = (
        "One image per tile: the model without a LoRA first (if on), then the "
        "LoRAs in natural order",
        "One label per line, in the same order",
        "Number of tiles",
    )
    FUNCTION = "sample"
    CATEGORY = "🫶 ComfyAssets/🧰 xyz-helpers"
    DESCRIPTION = (
        "Samples the same latent once per LoRA in a folder (model strength only) "
        "and returns the images with their labels, for epoch comparisons."
    )

    def sample(
        self,
        model: Any,
        vae: Any,
        positive: Any,
        negative: Any,
        latent: Dict[str, Any],
        seed: int,
        steps: int,
        cfg: float,
        sampler_name: str,
        scheduler: str,
        denoise: float,
        folder: str,
        strength: float,
        every: int,
        include_base: bool,
        label_prefix: str,
        include_pattern: str = "",
        exclude_pattern: str = "",
    ) -> Tuple[Any, str, int]:
        """Render every chosen LoRA and return (images, labels, count)."""
        files = list_loras(folder, every, include_pattern, exclude_pattern)
        if not files:
            raise ValueError(
                f"No LoRA files (.safetensors) found in '{folder}' "
                "after the include and exclude patterns"
            )
        tiles = plan_tiles(files, include_base, label_prefix)
        self.log_info(f"Rendering {len(tiles)} tiles from {folder}")
        settings = SampleSettings(
            model,
            vae,
            positive,
            negative,
            latent,
            seed,
            steps,
            cfg,
            sampler_name,
            scheduler,
            denoise,
            strength,
        )
        images = render_tiles(tiles, settings)
        return (images, "\n".join(tile.label for tile in tiles), len(tiles))

    @classmethod
    def IS_CHANGED(cls, folder: Optional[str] = "", **kwargs):
        """
        Run again when the LoRAs in the folder change, not only the inputs.

        When the folder cannot be listed this gives NaN, which never equals
        itself, so the node runs and sample() reports the error. ComfyUI
        passes None for a linked input here; an unknown folder gives NaN
        too, without scanning. An unknown pattern counts as no filter, so
        the stamp covers every file the run could match; a change upstream
        reruns the node through its ancestry.
        """
        if folder is None:
            return float("nan")
        include = kwargs.get("include_pattern") or ""
        exclude = kwargs.get("exclude_pattern") or ""
        try:
            files = list_candidates(str(folder), include, exclude)
        except Exception:  # noqa: BLE001 - sample() tells the user
            return float("nan")
        listing = [(file.name, _mtime(file.path)) for file in files]
        payload = json.dumps({"folder": str(folder), "files": listing})
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return -1.0
