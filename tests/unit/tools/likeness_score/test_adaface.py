"""The AdaFace network port: weight names, loading and the embedding recipe."""

import sys
from types import ModuleType

import numpy as np
import pytest
import torch

from kikotools.tools.likeness_score import adaface

TINY = {"out_dim": 6, "dim": 8, "depth": 2, "heads": 2}


def tiny_net():
    return adaface.AdaFaceViT(**TINY).eval()


def weights_of(net):
    """A CVLface state dict, which has no num_batches_tracked of its own."""
    return {
        f"model.net.{name}": value.clone()
        for name, value in net.state_dict().items()
        if not name.endswith("num_batches_tracked")
    }


def test_full_size_network_matches_the_published_weights():
    with torch.device("meta"):
        net = adaface.AdaFaceViT()

    shapes = {name: tuple(p.shape) for name, p in net.named_parameters()}

    assert shapes["pos_embed"] == (1, 196, 512)
    assert shapes["patch_embed.proj.weight"] == (512, 3, 8, 8)
    assert shapes["blocks.23.attn.qkv.weight"] == (1536, 512)
    assert "blocks.0.attn.qkv.bias" not in shapes
    assert shapes["blocks.23.mlp.fc1.weight"] == (1536, 512)
    assert shapes["feature.0.weight"] == (512, 196 * 512)
    assert shapes["feature.2.weight"] == (512, 512)
    assert shapes["feature.3.weight"] == (512,)


def test_network_gives_one_embedding_per_face():
    with torch.no_grad():
        assert tiny_net()(torch.zeros(3, 3, 112, 112)).shape == (3, 6)


def test_load_network_restores_the_weights(monkeypatch):
    trained = tiny_net()
    weights = {**weights_of(trained), "head.kernel": torch.zeros(1)}
    files = ModuleType("safetensors.torch")
    files.load_file = {"weights.safetensors": weights}.__getitem__
    monkeypatch.setitem(sys.modules, "safetensors", ModuleType("safetensors"))
    monkeypatch.setitem(sys.modules, "safetensors.torch", files)
    real = adaface.AdaFaceViT
    monkeypatch.setattr(adaface, "AdaFaceViT", lambda: real(**TINY))

    net = adaface.load_network("weights.safetensors")

    face = torch.rand(1, 3, 112, 112)
    with torch.no_grad():
        torch.testing.assert_close(net(face), trained(face))
    assert not net.training


@pytest.mark.parametrize("change", ["missing", "unexpected"])
def test_weights_that_do_not_fit_are_refused(change):
    weights = weights_of(tiny_net())
    if change == "missing":
        del weights["model.net.pos_embed"]
        name = "pos_embed"
    else:
        weights["model.net.extra"] = torch.zeros(1)
        name = "extra"

    with pytest.raises(RuntimeError, match=f"{change}.*{name}"):
        adaface.load_weights(tiny_net(), weights)


class Recorder(torch.nn.Module):
    """Returns fixed features and keeps the batch it was given."""

    def forward(self, batch):
        self.batch = batch
        return torch.tensor([[3.0, 0.0], [0.0, 4.0]])


def test_embedding_is_the_unit_sum_of_the_face_and_its_mirror():
    crop = np.zeros((112, 112, 3), dtype=np.uint8)
    crop[:, 0] = (255, 0, 51)
    net = Recorder()

    embedding = adaface.embed_face(net, crop, torch.device("cpu"))

    np.testing.assert_allclose(embedding, [0.6, 0.8], atol=1e-6)
    assert net.batch.shape == (2, 3, 112, 112)
    assert net.batch.dtype == torch.float32
    expected = torch.tensor([1.0, -1.0, -0.6])
    torch.testing.assert_close(net.batch[0, :, 5, 0], expected)
    torch.testing.assert_close(net.batch[1, :, 5, 111], expected)
