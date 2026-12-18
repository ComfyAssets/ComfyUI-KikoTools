"""The Kiko Model Folder Sampler's inputs, with their tooltips."""

from typing import Any, Dict, List, Tuple

from ...sampler_combo.logic import SAMPLERS, SCHEDULERS

Inputs = Dict[str, Tuple[Any, Dict[str, Any]]]

MAX_SEED = 0xFFFFFFFFFFFFFFFF
WEIGHT_DTYPES = ["default", "fp8_e4m3fn", "fp8_e4m3fn_fast", "fp8_e5m2"]
FOLDER_TOOLTIP = (
    "Folder relative to models/diffusion_models, or the full path of a folder "
    "listed in ComfyUI/user/kikotools/allowed_folders.txt. Subfolders are "
    "included; only .safetensors files are loaded"
)
FALLBACK = "used for a model without a recommended one, and for every model with "
FALLBACK += "use_model_settings off"


def _text(default: str, tooltip: str) -> Tuple[str, Dict[str, Any]]:
    return (
        "STRING",
        {
            "default": default,
            "multiline": False,
            "dynamicPrompts": False,
            "tooltip": tooltip,
        },
    )


def lora_names() -> List[str]:
    """ "None" first, then the LoRAs ComfyUI knows."""
    try:
        import folder_paths

        return ["None", *folder_paths.get_filename_list("loras")]
    except ImportError:
        return ["None"]


def _prompt_inputs() -> Inputs:
    return {
        "vae": ("VAE", {"tooltip": "Decodes every image"}),
        "positive_1": (
            "CONDITIONING",
            {"tooltip": "First positive prompt; gives images_1 and labels_1"},
        ),
        "negative": ("CONDITIONING", {"tooltip": "Negative prompt for every prompt"}),
        "latent": ("LATENT", {"tooltip": "Starting latent, batch size 1"}),
        "seed": (
            "INT",
            {
                "default": 0,
                "min": 0,
                "max": MAX_SEED,
                "control_after_generate": True,
                "tooltip": "Noise seed, the same for every image",
            },
        ),
    }


def _model_inputs() -> Inputs:
    return {
        "folder": _text("", FOLDER_TOOLTIP),
        "weight_dtype": (
            WEIGHT_DTYPES,
            {"tooltip": "Weight dtype of every model, as in Load Diffusion Model"},
        ),
        "lora_name": (
            lora_names(),
            {"tooltip": "LoRA applied to every model (model strength only)"},
        ),
        "lora_strength": (
            "FLOAT",
            {
                "default": 1.0,
                "min": -100.0,
                "max": 100.0,
                "step": 0.01,
                "tooltip": "Model strength of the LoRA (the text encoder is untouched)",
            },
        ),
    }


def _sampler_inputs() -> Inputs:
    return {
        "steps": (
            "INT",
            {"default": 20, "min": 1, "max": 10000, "tooltip": f"Steps, {FALLBACK}"},
        ),
        "cfg": (
            "FLOAT",
            {
                "default": 8.0,
                "min": 0.0,
                "max": 100.0,
                "step": 0.1,
                "round": 0.01,
                "tooltip": f"CFG, {FALLBACK}",
            },
        ),
        "sampler_name": (SAMPLERS, {"tooltip": f"Sampler, {FALLBACK}"}),
        "scheduler": (SCHEDULERS, {"tooltip": f"Scheduler, {FALLBACK}"}),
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
        "use_model_settings": (
            "BOOLEAN",
            {
                "default": True,
                "tooltip": "Each model's recommended steps, CFG, sampler and "
                "scheduler, as Model Recommended Settings finds them; off = the "
                "widget values for every model",
            },
        ),
    }


def required_inputs() -> Inputs:
    """The required inputs, in order."""
    return {**_prompt_inputs(), **_model_inputs(), **_sampler_inputs()}


def _slg_inputs() -> Inputs:
    def percent(default: float, tooltip: str) -> Tuple[str, Dict[str, Any]]:
        return (
            "FLOAT",
            {
                "default": default,
                "min": 0.0,
                "max": 1.0,
                "step": 0.001,
                "tooltip": tooltip,
            },
        )

    layers = "as in SkipLayerGuidanceDiTSimple, e.g. '22' or '7, 8, 9'"
    return {
        "slg_single_layers": _text(
            "",
            f"Single-block layers to skip on the negative pass, {layers}. "
            "Skip-layer guidance is off when both layer fields are empty",
        ),
        "slg_double_layers": _text(
            "", f"Double-block layers to skip on the negative pass, {layers}"
        ),
        "slg_start": percent(0.0, "Where skip-layer guidance starts (0 to 1)"),
        "slg_end": percent(1.0, "Where skip-layer guidance ends (0 to 1)"),
    }


def optional_inputs() -> Inputs:
    """The optional inputs, in order."""
    prompts: Inputs = {
        f"positive_{n}": (
            "CONDITIONING",
            {
                "tooltip": f"Positive prompt {n}; gives images_{n} and labels_{n}. "
                "Each model is loaded once for all prompts"
            },
        )
        for n in (2, 3, 4)
    }
    patterns: Inputs = {
        "include_pattern": _text("", "Regex the file name must match (empty = all)"),
        "exclude_pattern": _text("", "Regex of file names to skip (e.g. 'test|old')"),
    }
    prefix: Inputs = {
        "label_prefix": _text(
            "", "Text before each label: '<prefix><file name> (<settings>)'"
        )
    }
    return {**prompts, **patterns, **_slg_inputs(), **prefix}
