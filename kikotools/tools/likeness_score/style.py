"""Score how close each image is to a picture set's look, whoever is in it.

Copyright 2026 Peter Neill
Licensed under the Apache License, Version 2.0; see LICENSE-APACHE-2.0.txt and
THIRD_PARTY_NOTICES.md beside this file.

Ported from the Style score in Fizgig's ``src/fizgig/web/gallery_style.py`` (by
@Murf-Code) and ``_preprocess`` in ``src/fizgig/face_utils.py``. Changes: it works
on image tensors, the weights come from one pinned file instead of the Hugging Face
cache, and the device of the call is passed in. A score is only comparable with
Fizgig's while the sizes, the rounding and the calibration here stay the same.
"""

from typing import Any, Callable, Dict, Iterable, List, Sequence

import numpy as np
import torch
from PIL import Image

from .logic import to_bgr
from .runtime import check_interrupt, on_comfy_device, require

SHORTER_SIDE = 256
CROP_SIZE = 224
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)

CLOSEST = 8  # a varied set has no centre, so only the closest pictures count
# Raw similarities shown as 0 and 1. Unrelated pictures already reach about 0.78.
SHOWN_AS_0 = 0.75
SHOWN_AS_1 = 0.95

# config.json of facebook/dinov2-base, where it differs from the class defaults or
# decides the shape of the network.
DINOV2_BASE: Dict[str, Any] = {
    "hidden_size": 768,
    "num_hidden_layers": 12,
    "num_attention_heads": 12,
    "mlp_ratio": 4,
    "image_size": 518,
    "patch_size": 14,
    "layer_norm_eps": 1e-6,
}


class _StyleNetwork(torch.nn.Module):
    """The tokens of a transformers model.

    Wrapped because ComfyUI's ModelPatcher assigns ``device`` to the module it
    holds, and that is a read-only property on transformers models.
    """

    def __init__(self, model: torch.nn.Module):
        super().__init__()
        self.model = model

    def forward(self, batch: torch.Tensor) -> torch.Tensor:
        tokens: torch.Tensor = self.model(pixel_values=batch).last_hidden_state
        return tokens


def load_network(path: str) -> torch.nn.Module:
    """DINOv2-base with the file's weights, in eval mode, float32 on the CPU."""
    from safetensors.torch import load_file

    transformers = require("transformers")
    # Not load_state_dict: transformers 5 renamed the layers, and only
    # from_pretrained translates the file's names. Without a model name it has
    # nothing to look up on the Hub.
    model, info = transformers.Dinov2Model.from_pretrained(
        None,
        config=transformers.Dinov2Config(**DINOV2_BASE),
        state_dict=load_file(path),
        output_loading_info=True,
    )
    missing, unexpected = info["missing_keys"], info["unexpected_keys"]
    if missing or unexpected:
        raise RuntimeError(
            "The DINOv2 weights do not fit the network "
            f"(missing {sorted(missing)[:4]}, unexpected {sorted(unexpected)[:4]})"
        )
    return _StyleNetwork(model).float().eval()


def preprocess(image: torch.Tensor) -> torch.Tensor:
    """One H x W x C image in 0..1 as DINOv2's 1 x 3 x 224 x 224 input."""
    picture = Image.fromarray(np.ascontiguousarray(to_bgr(image)[..., ::-1]))
    scale = SHORTER_SIDE / min(picture.size)
    width, height = (max(CROP_SIZE, round(side * scale)) for side in picture.size)
    picture = picture.resize((width, height), Image.Resampling.BICUBIC)
    left, top = (width - CROP_SIZE) // 2, (height - CROP_SIZE) // 2
    crop = picture.crop((left, top, left + CROP_SIZE, top + CROP_SIZE))
    pixels = np.asarray(crop, dtype=np.float32) / 255
    mean = np.array(IMAGENET_MEAN, dtype=np.float32)
    std = np.array(IMAGENET_STD, dtype=np.float32)
    return torch.from_numpy((pixels - mean) / std).permute(2, 0, 1)[None]


def style_vector(
    net: Callable[[torch.Tensor], torch.Tensor],
    image: torch.Tensor,
    device: torch.device,
) -> np.ndarray:
    """The mean and spread of the patch tokens, as one unit vector."""
    with torch.no_grad():
        patches = net(preprocess(image).to(device))[0, 1:]  # 0 is the class token
        joined = torch.cat([patches.mean(0), patches.std(0)])
    vector = joined.cpu().numpy()
    unit: np.ndarray = vector / (np.linalg.norm(vector) + 1e-8)
    return unit


def shown_score(raw: float) -> float:
    """A mean similarity as the 0..1 score Fizgig shows."""
    share = (raw - SHOWN_AS_0) / (SHOWN_AS_1 - SHOWN_AS_0)
    return round(min(1.0, max(0.0, share)), 4)


def style_score(references: Sequence[np.ndarray], vector: np.ndarray) -> float:
    """The score of one picture from its closest reference pictures."""
    similarities = np.sort(np.stack(references) @ vector)[::-1]
    return shown_score(float(similarities[:CLOSEST].mean()))


def score_style(
    style_reference: Iterable[torch.Tensor],
    images: Iterable[torch.Tensor],
    dinov2_path: str,
) -> List[float]:
    """One style score per image, 0..1."""
    net = load_network(dinov2_path)
    with on_comfy_device(net) as device:

        def embed(image: torch.Tensor) -> np.ndarray:
            check_interrupt()
            return style_vector(net, image, device)

        references = [embed(picture) for picture in style_reference]
        return [style_score(references, embed(image)) for image in images]
