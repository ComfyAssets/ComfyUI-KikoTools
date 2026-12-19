"""Render the models: load one, sample every prompt, decode, unload, next."""

import gc
import importlib
import logging
from typing import Any, Dict, List, NamedTuple, Optional

import torch

from .logic import ModelPlan

logger = logging.getLogger(__name__)

PROMPTS = 4


class SkipLayers(NamedTuple):
    """Skip-layer guidance, as core SkipLayerGuidanceDiTSimple takes it."""

    single_layers: str
    double_layers: str
    start: float
    end: float

    @property
    def enabled(self) -> bool:
        return bool(self.single_layers.strip() or self.double_layers.strip())


class SampleInputs(NamedTuple):
    """What every model shares."""

    vae: Any
    positives: List[Optional[Any]]  # PROMPTS entries, None when not connected
    negative: Any
    latent: Any
    seed: int
    denoise: float
    weight_dtype: str
    lora_path: Optional[str]  # None for no LoRA
    lora_strength: float
    skip_layers: SkipLayers


class _Comfy(NamedTuple):
    utils: Any
    sd: Any
    model_management: Any
    nodes: Any
    slg: Any


def _comfy() -> _Comfy:
    """ComfyUI's own modules, imported when a run starts."""
    load = importlib.import_module
    return _Comfy(
        load("comfy.utils"),
        load("comfy.sd"),
        load("comfy.model_management"),
        load("nodes"),
        load("comfy_extras.nodes_slg"),
    )


def model_options(weight_dtype: str) -> Dict[str, Any]:
    """The loader options for a weight dtype, as UNETLoader.load_unet builds them."""
    options: Dict[str, Any] = {}
    if weight_dtype == "fp8_e4m3fn":
        options["dtype"] = torch.float8_e4m3fn
    elif weight_dtype == "fp8_e4m3fn_fast":
        options["dtype"] = torch.float8_e4m3fn
        options["fp8_optimizations"] = True
    elif weight_dtype == "fp8_e5m2":
        options["dtype"] = torch.float8_e5m2
    return options


def _check_latent(latent: Any) -> None:
    samples = latent.get("samples") if isinstance(latent, dict) else None
    batch = getattr(samples, "shape", (1,))[0]
    if batch != 1:
        raise ValueError(
            f"Model Folder Sampler needs a latent with batch size 1, not {batch}: "
            "it renders one image per model and prompt"
        )


def _with_lora(model: Any, inputs: SampleInputs, comfy: _Comfy) -> Any:
    """The model with the LoRA on a clone, as LoraLoaderModelOnly does it."""
    if inputs.lora_path is None or inputs.lora_strength == 0:
        return model
    lora, metadata = comfy.utils.load_torch_file(
        inputs.lora_path, safe_load=True, return_metadata=True
    )
    patched, _ = comfy.sd.load_lora_for_models(
        model, None, lora, inputs.lora_strength, 0, lora_metadata=metadata
    )
    return patched


def _with_skip_layers(model: Any, skip: SkipLayers, comfy: _Comfy) -> Any:
    """Core SkipLayerGuidanceDiTSimple's patch, when a layer field is set."""
    if not skip.enabled:
        return model
    output = comfy.slg.SkipLayerGuidanceDiTSimple.execute(
        model,
        skip.start,
        skip.end,
        double_layers=skip.double_layers,
        single_layers=skip.single_layers,
    )
    return output.result[0]


def _prepared(plan: ModelPlan, inputs: SampleInputs, comfy: _Comfy) -> Any:
    model = comfy.sd.load_diffusion_model(
        plan.file.path, model_options=model_options(inputs.weight_dtype)
    )
    model = _with_lora(model, inputs, comfy)
    return _with_skip_layers(model, inputs.skip_layers, comfy)


class TileError(ValueError):
    """A tile that cannot go in the sheet; raised as it is, never wrapped."""


def _check_one_image(images: torch.Tensor, plan: ModelPlan, prompt: int) -> None:
    """Each tile must be one image, or images and labels would not line up."""
    shape = tuple(images.shape)
    if len(shape) != 4 or shape[0] != 1:
        raise TileError(
            f"'{plan.file.name}' with positive_{prompt} decoded to shape {shape}, "
            "not one image (1, height, width, channels). A video latent decodes "
            "to several frames; use an image model's latent."
        )


def _sample(
    model: Any, positive: Any, plan: ModelPlan, inputs: SampleInputs, comfy: _Comfy
) -> torch.Tensor:
    settings = plan.settings
    (latent,) = comfy.nodes.common_ksampler(
        model,
        inputs.seed,
        settings.steps,
        settings.cfg,
        settings.sampler_name,
        settings.scheduler,
        positive,
        inputs.negative,
        inputs.latent,
        denoise=inputs.denoise,
    )
    (images,) = comfy.nodes.VAEDecode().decode(inputs.vae, latent)
    return images


def _render(
    plan: ModelPlan, inputs: SampleInputs, comfy: _Comfy
) -> List[Optional[torch.Tensor]]:
    """Every connected prompt with one model; the model is gone when this returns."""
    model = None
    try:
        model = _prepared(plan, inputs, comfy)
        tiles: List[Optional[torch.Tensor]] = []
        for number, positive in enumerate(inputs.positives, start=1):
            image = None
            if positive is not None:
                image = _sample(model, positive, plan, inputs, comfy)
                _check_one_image(image, plan, number)
            tiles.append(image)
        return tiles
    except (TileError, comfy.model_management.InterruptProcessingException):
        raise
    except Exception as error:
        if _is_oom(error, comfy):
            _name_the_file(error, plan)
            raise
        raise RuntimeError(
            f"Model Folder Sampler: '{plan.file.name}' failed: {error}"
        ) from error
    finally:
        _release_states(comfy)
        _unload_model(model, comfy)
        del model
        _free(comfy)


def _is_oom(error: Exception, comfy: _Comfy) -> bool:
    """Whether ComfyUI would treat this as out of memory.

    It must reach ComfyUI as itself, or core skips its OOM report and its
    unload of every model. Older ComfyUI, without is_oom, checks the type.
    """
    is_oom = getattr(comfy.model_management, "is_oom", None)
    if is_oom is not None:
        return bool(is_oom(error))
    oom_type = getattr(torch.cuda, "OutOfMemoryError", None)
    return oom_type is not None and isinstance(error, oom_type)


def _name_the_file(error: Exception, plan: ModelPlan) -> None:
    """Put the file name in the error's message, or log it if that won't show."""
    name = f"Model Folder Sampler: '{plan.file.name}' ran out of memory"
    original = error.args
    try:
        error.args = (f"{name}: {error}",) + tuple(original[1:])
    except Exception:  # an exception type with read-only args
        logger.error(name)
        return
    if plan.file.name not in str(error):  # a type whose message ignores args
        error.args = original
        logger.error(name)


def _release_states(comfy: _Comfy) -> None:
    """Release the per-sample model states core sampling registered.

    Core keeps them until the node ends, and they can hold the model, so a
    sweep would pile one up per sample. Older ComfyUI has none to release.
    """
    cleanup = getattr(comfy.model_management, "cleanup_ephemeral_models", None)
    if cleanup is not None:
        cleanup()


def _unload_model(model: Any, comfy: _Comfy) -> None:
    """Unload this model and its clones on every device, and nothing else.

    A resident VAE or another branch's model stays loaded. Nothing loaded
    when loading failed, so there is nothing to unload. Older ComfyUI,
    without unload_model_and_clones, unloads every model.
    """
    if model is None:
        return
    unload = getattr(comfy.model_management, "unload_model_and_clones", None)
    if unload is None:
        comfy.model_management.unload_all_models()
    else:
        unload(model, all_devices=True)


def _free(comfy: _Comfy) -> None:
    """Free what the model left, so memory holds one model at a time."""
    comfy.model_management.cleanup_models()
    gc.collect()
    comfy.model_management.soft_empty_cache()


def _join(images: List[torch.Tensor], plans: List[ModelPlan]) -> torch.Tensor:
    first = tuple(images[0].shape[1:])
    for image, plan in zip(images, plans):
        if tuple(image.shape[1:]) != first:
            raise ValueError(
                f"The models' images came out in different sizes: "
                f"'{plans[0].file.name}' is {first[1]}x{first[0]}, "
                f"'{plan.file.name}' is {image.shape[2]}x{image.shape[1]}. They "
                "share one latent, so check the models and the VAE."
            )
    return torch.cat(images, dim=0)


def render_models(
    plans: List[ModelPlan], inputs: SampleInputs
) -> List[Optional[torch.Tensor]]:
    """One IMAGE batch per prompt (a tile per model, in plan order), None if unset."""
    _check_latent(inputs.latent)
    comfy = _comfy()
    per_model = []
    for number, plan in enumerate(plans, start=1):
        comfy.model_management.throw_exception_if_processing_interrupted()
        logger.info(
            f"Model Folder Sampler: model {number}/{len(plans)}, {plan.file.name}"
        )
        per_model.append(_render(plan, inputs, comfy))
    batches: List[Optional[torch.Tensor]] = []
    for prompt, positive in enumerate(inputs.positives):
        tiles = [tiles[prompt] for tiles in per_model]
        batches.append(None if positive is None else _join(tiles, plans))
    return batches
