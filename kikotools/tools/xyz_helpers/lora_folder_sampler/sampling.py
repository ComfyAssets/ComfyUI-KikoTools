"""Render the tiles: apply each LoRA to a clone of the model, sample, decode."""

from typing import Any, List, NamedTuple

from .logic import Tile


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


def render_tiles(tiles: List[Tile], settings: SampleSettings) -> Any:
    """One image per tile, as one IMAGE batch in tile order."""
    raise NotImplementedError("LoRA Folder Sampler sampling is not built yet")
