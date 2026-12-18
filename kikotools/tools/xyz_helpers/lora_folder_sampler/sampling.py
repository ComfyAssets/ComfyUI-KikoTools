"""Render the tiles: apply each LoRA to a clone of the model, sample, decode."""

import importlib
import logging
from typing import Any, List, NamedTuple

import torch

from .logic import Tile

logger = logging.getLogger(__name__)


class SampleSettings(NamedTuple):
    """What every tile shares."""

    model: Any
    vae: Any
    positive: Any
    negative: Any
    latent: Any
    seed: int
    steps: int
    cfg: float
    sampler_name: str
    scheduler: str
    denoise: float
    strength: float


class _Comfy(NamedTuple):
    utils: Any
    sd: Any
    model_management: Any
    nodes: Any


def _comfy() -> _Comfy:
    """ComfyUI's own modules, imported when a run starts."""
    load = importlib.import_module
    return _Comfy(
        load("comfy.utils"),
        load("comfy.sd"),
        load("comfy.model_management"),
        load("nodes"),
    )


def _check_latent(latent: Any) -> None:
    samples = latent.get("samples") if isinstance(latent, dict) else None
    batch = getattr(samples, "shape", (1,))[0]
    if batch != 1:
        raise ValueError(
            f"LoRA Folder Sampler needs a latent with batch size 1, not {batch}: "
            "it renders one image per LoRA"
        )


def _model_for(tile: Tile, settings: SampleSettings, comfy: _Comfy) -> Any:
    """The model with the tile's LoRA on a clone, as LoraLoaderModelOnly does it."""
    if tile.path is None or settings.strength == 0:
        return settings.model
    lora, metadata = comfy.utils.load_torch_file(
        tile.path, safe_load=True, return_metadata=True
    )
    model, _ = comfy.sd.load_lora_for_models(
        settings.model, None, lora, settings.strength, 0, lora_metadata=metadata
    )
    return model


def _render(tile: Tile, settings: SampleSettings, comfy: _Comfy) -> torch.Tensor:
    model = _model_for(tile, settings, comfy)
    (latent,) = comfy.nodes.common_ksampler(
        model,
        settings.seed,
        settings.steps,
        settings.cfg,
        settings.sampler_name,
        settings.scheduler,
        settings.positive,
        settings.negative,
        settings.latent,
        denoise=settings.denoise,
    )
    del model  # the clone and its LoRA weights go before the next tile
    (images,) = comfy.nodes.VAEDecode().decode(settings.vae, latent)
    _check_one_image(images, tile)
    return images


def _check_one_image(images: torch.Tensor, tile: Tile) -> None:
    """Each tile must be one image, or images and labels would not line up."""
    shape = tuple(images.shape)
    if len(shape) != 4 or shape[0] != 1:
        raise ValueError(
            f"Tile '{tile.label}' decoded to shape {shape}, not one image "
            "(1, height, width, channels). A video latent decodes to several "
            "frames; use an image model's latent."
        )


def _join(images: List[torch.Tensor], tiles: List[Tile]) -> torch.Tensor:
    first = tuple(images[0].shape[1:])
    for image, tile in zip(images, tiles):
        if tuple(image.shape[1:]) != first:
            raise ValueError(
                f"The tiles came out in different sizes: '{tiles[0].label}' is "
                f"{first[1]}x{first[0]}, '{tile.label}' is "
                f"{image.shape[2]}x{image.shape[1]}. They share one latent, so "
                "this should not happen; check the model and VAE."
            )
    return torch.cat(images, dim=0)


def render_tiles(tiles: List[Tile], settings: SampleSettings) -> torch.Tensor:
    """One image per tile, as one IMAGE batch in tile order."""
    _check_latent(settings.latent)
    comfy = _comfy()
    images = []
    for number, tile in enumerate(tiles, start=1):
        comfy.model_management.throw_exception_if_processing_interrupted()
        logger.info(f"LoRA Folder Sampler: tile {number}/{len(tiles)}, {tile.label}")
        images.append(_render(tile, settings, comfy))
    return _join(images, tiles)
