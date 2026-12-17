"""AdaFace ViT-Base: turns an aligned face into a 512-d identity embedding.

Copyright 2026 Peter Neill
Licensed under the Apache License, Version 2.0; see LICENSE-APACHE-2.0.txt and
THIRD_PARTY_NOTICES.md beside this file.

Ported from Fizgig's ``src/fizgig/face_vit.py``. Changes: type hints and
formatting, weight loading split from the network, and the device of the call is
passed in. The network itself is CVLface's ViT 'base'
(https://github.com/mk-minchul/CVLface, MIT, Copyright (c) 2022 Minchul Kim).

The weights are not part of this package and are for non-commercial research use.
"""

from typing import Dict

import numpy as np
import torch
from torch import nn

WEIGHTS_PREFIX = "model.net."


class _Attention(nn.Module):
    def __init__(self, dim: int, heads: int):
        super().__init__()
        self.heads = heads
        self.scale = (dim // heads) ** -0.5
        self.qkv = nn.Linear(dim, dim * 3, bias=False)
        self.proj = nn.Linear(dim, dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, n, d = x.shape
        qkv = self.qkv(x).reshape(b, n, 3, self.heads, d // self.heads)
        q, k, v = qkv.permute(2, 0, 3, 1, 4)
        attention = ((q @ k.transpose(-2, -1)) * self.scale).softmax(-1)
        out: torch.Tensor = self.proj((attention @ v).transpose(1, 2).reshape(b, n, d))
        return out


class _Mlp(nn.Module):
    def __init__(self, dim: int, hidden: int):
        super().__init__()
        self.fc1 = nn.Linear(dim, hidden)
        self.act = nn.ReLU6()
        self.fc2 = nn.Linear(hidden, dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out: torch.Tensor = self.fc2(self.act(self.fc1(x)))
        return out


class _Block(nn.Module):
    def __init__(self, dim: int, heads: int, ratio: int):
        super().__init__()
        self.norm1 = nn.LayerNorm(dim)
        self.norm2 = nn.LayerNorm(dim)
        self.attn = _Attention(dim, heads)
        self.mlp = _Mlp(dim, dim * ratio)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.norm1(x))
        out: torch.Tensor = x + self.mlp(self.norm2(x))
        return out


class _PatchEmbed(nn.Module):
    def __init__(self, dim: int, patch: int):
        super().__init__()
        self.proj = nn.Conv2d(3, dim, patch, patch)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out: torch.Tensor = self.proj(x).flatten(2).transpose(1, 2)
        return out


class AdaFaceViT(nn.Module):
    """Input: N x 3 x 112 x 112 aligned RGB faces in -1..1. Output: N x out_dim."""

    def __init__(
        self,
        out_dim: int = 512,
        dim: int = 512,
        depth: int = 24,
        heads: int = 16,
        ratio: int = 3,
        patch: int = 8,
        size: int = 112,
    ):
        super().__init__()
        patches = (size // patch) ** 2
        self.patch_embed = _PatchEmbed(dim, patch)
        self.pos_embed = nn.Parameter(torch.zeros(1, patches, dim))
        self.blocks = nn.ModuleList([_Block(dim, heads, ratio) for _ in range(depth)])
        self.norm = nn.LayerNorm(dim)
        self.feature = nn.Sequential(
            nn.Linear(dim * patches, dim, bias=False),
            nn.BatchNorm1d(dim, eps=2e-5),
            nn.Linear(dim, out_dim, bias=False),
            nn.BatchNorm1d(out_dim, eps=2e-5),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.patch_embed(x) + self.pos_embed
        for block in self.blocks:
            x = block(x)
        out: torch.Tensor = self.feature(self.norm(x).flatten(1))
        return out


def load_weights(net: nn.Module, weights: Dict[str, torch.Tensor]) -> None:
    """Copy a CVLface state dict into the network, refusing one that does not fit."""
    weights = {
        name[len(WEIGHTS_PREFIX) :]: value
        for name, value in weights.items()
        if name.startswith(WEIGHTS_PREFIX)
    }
    missing, unexpected = net.load_state_dict(weights, strict=False)
    missing = [name for name in missing if not name.endswith("num_batches_tracked")]
    if missing or unexpected:
        raise RuntimeError(
            "The AdaFace weights do not fit the network "
            f"(missing {missing[:4]}, unexpected {unexpected[:4]})"
        )


def load_network(path: str) -> nn.Module:
    """The network with the file's weights, in eval mode, float32 on the CPU."""
    from safetensors.torch import load_file

    net = AdaFaceViT()
    load_weights(net, load_file(path))
    return net.eval()


def embed_face(net: nn.Module, crop: np.ndarray, device: torch.device) -> np.ndarray:
    """Unit embedding of a 112x112 RGB uint8 face: the face plus its mirror image."""
    face = torch.from_numpy(crop.copy()).to(device).permute(2, 0, 1).float()
    face = ((face / 255 - 0.5) / 0.5)[None]
    with torch.no_grad():
        total = net(torch.cat([face, face.flip(3)])).sum(0)
        unit: np.ndarray = (total / total.norm()).cpu().numpy()
    return unit
