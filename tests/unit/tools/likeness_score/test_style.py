"""The style score: preprocessing, the DINOv2 loader, vectors and the score."""

import sys
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest
import torch

from kikotools.tools.likeness_score import style

from .fakes import see_through

CPU = torch.device("cpu")


# --- preprocessing ----------------------------------------------------------


def test_pixels_are_normalized_like_imagenet():
    image = torch.tensor([1.0, 0.0, 0.2]).expand(300, 400, 3)

    batch = style.preprocess(image)

    assert batch.shape == (1, 3, 224, 224)
    assert batch.dtype == torch.float32
    expected = torch.tensor(
        [(1 - 0.485) / 0.229, (0 - 0.456) / 0.224, (0.2 - 0.406) / 0.225]
    )
    torch.testing.assert_close(batch[0, :, 0, 0], expected)
    torch.testing.assert_close(batch[0, :, 223, 223], expected)


def test_the_crop_is_the_center_of_the_256_pixel_picture():
    image = torch.zeros(256, 300, 3)  # already 256 on its shorter side
    image[16, 38] = 1.0  # the crop's first pixel: (256-224)/2 and (300-224)/2

    batch = style.preprocess(image)[0, 0]

    assert batch[0, 0] == batch.max() > batch[1:, 1:].max()


@pytest.mark.parametrize("height, width", [(1024, 512), (512, 1024)])
def test_the_shorter_side_becomes_256(height, width):
    # A white square of 128 pixels is 64 wide once the shorter side is halved.
    image = torch.zeros(height, width, 3)
    top, left = height // 2 - 64, width // 2 - 64
    image[top : top + 128, left : left + 128] = 1.0

    middle = style.preprocess(image)[0, 0, 112]

    assert int((middle > 0).sum()) == 64


def test_the_resize_is_bicubic():
    # Only bicubic overshoots beside an edge; bilinear and nearest stay in range.
    image = torch.full((1024, 1024, 3), 0.25)
    image[:, 514:] = 0.75

    red = style.preprocess(image)[0, 0] * 0.229 + 0.485

    assert red.min() < 0.24 and red.max() > 0.76


def test_the_style_does_not_see_hidden_pixels():
    rgba, on_white = see_through()

    torch.testing.assert_close(
        style.preprocess(rgba), style.preprocess(on_white), rtol=0, atol=0
    )


# --- network ----------------------------------------------------------------


@pytest.fixture
def transformers(monkeypatch):
    """A stand-in for transformers: CI does not have it."""
    seen = SimpleNamespace(problems={}, config=None, state_dict=None)

    class Dinov2Config:
        def __init__(self, **settings):
            self.settings = settings

    class Dinov2Model(torch.nn.Module):
        @property
        def device(self):  # read-only, as on every transformers model
            return CPU

        @classmethod
        def from_pretrained(cls, name, config, state_dict, output_loading_info):
            assert name is None  # nothing to look up on the Hub
            assert output_loading_info
            seen.config, seen.state_dict = config.settings, state_dict
            info = {"missing_keys": [], "unexpected_keys": [], **seen.problems}
            return cls(), info

        def forward(self, pixel_values):
            tokens = torch.arange(6.0).reshape(1, 3, 2)
            return SimpleNamespace(last_hidden_state=tokens + pixel_values.sum())

    module = ModuleType("transformers")
    module.Dinov2Config, module.Dinov2Model = Dinov2Config, Dinov2Model
    files = ModuleType("safetensors.torch")
    files.load_file = {"dinov2.safetensors": {"weight": "value"}}.__getitem__
    monkeypatch.setitem(sys.modules, "transformers", module)
    monkeypatch.setitem(sys.modules, "safetensors", ModuleType("safetensors"))
    monkeypatch.setitem(sys.modules, "safetensors.torch", files)
    return seen


def test_the_network_is_built_from_the_file_and_a_local_config(transformers):
    net = style.load_network("dinov2.safetensors")

    assert transformers.state_dict == {"weight": "value"}
    config = transformers.config
    assert (config["hidden_size"], config["num_hidden_layers"]) == (768, 12)
    assert (config["image_size"], config["patch_size"]) == (518, 14)
    assert not net.training
    with torch.no_grad():
        torch.testing.assert_close(
            net(torch.zeros(1, 3, 2, 2)), torch.arange(6.0).reshape(1, 3, 2)
        )


def test_comfyui_can_note_the_device_on_the_network(transformers):
    # Its ModelPatcher assigns model.device, which transformers makes read-only.
    net = style.load_network("dinov2.safetensors")

    net.device = CPU

    assert net.device == CPU


@pytest.mark.parametrize("problem", ["missing_keys", "unexpected_keys"])
def test_weights_that_do_not_fit_are_refused(transformers, problem):
    transformers.problems = {problem: {"layernorm.weight"}}

    with pytest.raises(RuntimeError, match="DINOv2.*layernorm.weight"):
        style.load_network("dinov2.safetensors")


# --- vectors ----------------------------------------------------------------


def test_a_vector_is_the_mean_and_spread_of_the_patch_tokens():
    tokens = torch.tensor([[[99.0, -99.0], [1.0, 2.0], [3.0, 2.0]]])

    vector = style.style_vector(lambda batch: tokens, torch.zeros(8, 8, 3), CPU)

    # Without the class token: means 2 and 2, sample deviations sqrt(2) and 0.
    expected = np.array([2.0, 2.0, 2**0.5, 0.0]) / 10**0.5
    np.testing.assert_allclose(vector, expected, atol=1e-6)


# --- scores -----------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, shown",
    [(0.75, 0.0), (0.95, 1.0), (0.85, 0.5), (0.5, 0.0), (0.99, 1.0), (0.94516, 0.9758)],
)
def test_the_shown_score_is_calibrated_and_clamped(raw, shown):
    assert style.shown_score(raw) == shown


def unit(cosine):
    """A unit vector with this cosine similarity to (1, 0)."""
    return np.array([cosine, (1 - cosine**2) ** 0.5], dtype=np.float32)


def test_only_the_eight_closest_pictures_count():
    references = [unit(0.1)] * 3 + [unit(0.9)] * 4 + [unit(0.8)] * 4 + [unit(0.2)]

    assert style.style_score(references, unit(1.0)) == pytest.approx(0.5, abs=1e-4)


def test_fewer_than_eight_pictures_all_count():
    references = [unit(0.8), unit(0.9)]

    assert style.style_score(references, unit(1.0)) == pytest.approx(0.5, abs=1e-4)


@pytest.fixture
def fake_network(monkeypatch):
    """The vector of a picture comes from its value instead of the network."""
    log = []

    def style_vector(net, image, device):
        log.append((net, image))
        return unit(image)

    monkeypatch.setattr(style, "load_network", lambda path: f"net of {path}")
    monkeypatch.setattr(style, "style_vector", style_vector)
    return log


def test_every_picture_is_embedded_once(fake_network):
    scores = style.score_style([1.0, 1.0], [1.0, 0.85, 0.0], "file")

    assert scores == pytest.approx([1.0, 0.5, 0.0], abs=1e-4)
    assert all(type(score) is float for score in scores)
    assert fake_network == [("net of file", v) for v in (1.0, 1.0, 1.0, 0.85, 0.0)]


def test_the_run_can_be_cancelled_between_pictures(fake_network, monkeypatch):
    checks = []

    def cancel_at_the_third():
        checks.append(1)
        if len(checks) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(style, "check_interrupt", cancel_at_the_third)

    with pytest.raises(KeyboardInterrupt):
        style.score_style([1.0, 1.0], [1.0, 1.0], "file")

    assert len(fake_network) == 2
