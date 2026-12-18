"""Render the models: load one, sample every prompt, decode, unload, next."""

from typing import Any, List, NamedTuple, Optional

import torch

from .logic import ModelPlan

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


def render_models(
    plans: List[ModelPlan], inputs: SampleInputs
) -> List[Optional[torch.Tensor]]:
    """One IMAGE batch per prompt (a tile per model, in plan order), None if unset."""
    raise NotImplementedError("Kiko Model Folder Sampler: sampling comes next")
