"""The sampling loop, with the comfy modules replaced by recording fakes."""

import types

import pytest
import torch

from kikotools.tools.xyz_helpers.lora_folder_sampler import (
    KikoLoraFolderSamplerNode,
)
from kikotools.tools.xyz_helpers.lora_folder_sampler.logic import Tile
from kikotools.tools.xyz_helpers.lora_folder_sampler.sampling import (
    SampleSettings,
    render_tiles,
)


class FakeModel:
    """A ModelPatcher that only knows its patches and how to clone itself."""

    def __init__(self, patches=()):
        self.patches = list(patches)

    def clone(self):
        return FakeModel(self.patches)


class FakeComfy:
    """comfy.utils, comfy.sd, comfy.model_management and nodes, recording calls."""

    def __init__(self, monkeypatch, sizes=None, shapes=None):
        self.calls = []
        self.sampled = []
        self.sizes = sizes or {}
        self.shapes = shapes or {}
        self.interrupt_after = None
        utils = types.ModuleType("comfy.utils")
        utils.load_torch_file = self.load_torch_file
        sd = types.ModuleType("comfy.sd")
        sd.load_lora_for_models = self.load_lora_for_models
        mm = types.ModuleType("comfy.model_management")
        mm.throw_exception_if_processing_interrupted = self.check
        nodes = types.ModuleType("nodes")
        nodes.common_ksampler = self.common_ksampler
        nodes.VAEDecode = lambda: types.SimpleNamespace(decode=self.decode)
        package = types.ModuleType("comfy")
        package.utils, package.sd, package.model_management = utils, sd, mm
        for name, module in {
            "comfy": package,
            "comfy.utils": utils,
            "comfy.sd": sd,
            "comfy.model_management": mm,
            "nodes": nodes,
        }.items():
            monkeypatch.setitem(__import__("sys").modules, name, module)

    def load_torch_file(self, path, safe_load=False, return_metadata=False):
        self.calls.append(("load", path, safe_load, return_metadata))
        return {"lora": path}, {"meta": path}

    def load_lora_for_models(self, model, clip, lora, strength, strength_clip, **kw):
        self.calls.append(("apply", model, clip, strength, strength_clip, kw))
        patched = model.clone()
        patched.patches.append(lora["lora"])
        return patched, None

    def check(self):
        if self.interrupt_after is not None and len(self.sampled) >= (
            self.interrupt_after
        ):
            raise InterruptedError("cancelled")

    def common_ksampler(self, model, seed, steps, cfg, sampler, scheduler, *rest, **kw):
        self.sampled.append(list(model.patches))
        self.calls.append(("sample", seed, steps, cfg, sampler, scheduler, rest, kw))
        return ({"samples": len(self.sampled)},)

    def decode(self, vae, samples):
        index = samples["samples"]
        height, width = self.sizes.get(index, (8, 8))
        shape = self.shapes.get(index, (1, height, width, 3))
        return (torch.full(shape, float(index)),)


@pytest.fixture
def comfy_fakes(monkeypatch):
    return FakeComfy(monkeypatch)


def settings(model, strength=1.0, latent=None):
    return SampleSettings(
        model=model,
        vae="V",
        positive="P",
        negative="N",
        latent=latent or {"samples": torch.zeros(1, 4, 1, 1)},
        seed=7,
        steps=8,
        cfg=1.0,
        sampler_name="euler",
        scheduler="simple",
        denoise=0.9,
        strength=strength,
    )


TILES = [Tile("no LoRA", None), Tile("epoch 1", "/l/a1"), Tile("epoch 2", "/l/a2")]


class TestRenderTiles:
    def test_base_tile_first_then_each_lora_on_its_own(self, comfy_fakes):
        model = FakeModel()
        images = render_tiles(TILES, settings(model))
        assert comfy_fakes.sampled == [[], ["/l/a1"], ["/l/a2"]]
        assert images.shape == (3, 8, 8, 3)
        assert images[:, 0, 0, 0].tolist() == [1.0, 2.0, 3.0]

    def test_the_input_model_is_unchanged(self, comfy_fakes):
        model = FakeModel()
        render_tiles(TILES, settings(model))
        assert model.patches == []
        applied = [c for c in comfy_fakes.calls if c[0] == "apply"]
        assert all(call[1] is model for call in applied)

    def test_model_only_lora_as_the_core_loader(self, comfy_fakes):
        render_tiles(TILES[1:2], settings(FakeModel(), strength=0.75))
        load, apply, _ = comfy_fakes.calls
        assert load == ("load", "/l/a1", True, True)
        assert apply[2:5] == (None, 0.75, 0)
        assert apply[5] == {"lora_metadata": {"meta": "/l/a1"}}

    def test_the_ksampler_inputs(self, comfy_fakes):
        render_tiles(TILES[:1], settings(FakeModel()))
        sample = comfy_fakes.calls[0]
        assert sample[1:6] == (7, 8, 1.0, "euler", "simple")
        assert sample[6][:2] == ("P", "N")
        assert sample[7] == {"denoise": 0.9}

    def test_strength_zero_reads_no_file(self, comfy_fakes):
        render_tiles(TILES[1:], settings(FakeModel(), strength=0.0))
        assert [c[0] for c in comfy_fakes.calls] == ["sample", "sample"]

    def test_a_cancel_stops_between_tiles(self, comfy_fakes):
        comfy_fakes.interrupt_after = 1
        with pytest.raises(InterruptedError):
            render_tiles(TILES, settings(FakeModel()))
        assert len(comfy_fakes.sampled) == 1

    def test_different_sizes_say_so(self, monkeypatch):
        FakeComfy(monkeypatch, sizes={2: (16, 8)})
        with pytest.raises(ValueError, match="different sizes.*epoch 1"):
            render_tiles(TILES, settings(FakeModel()))

    @pytest.mark.parametrize(
        "shape, shown",
        [((5, 8, 8, 3), r"\(5, 8, 8, 3\)"), ((8, 8, 3), r"\(8, 8, 3\)")],
    )
    def test_a_tile_must_decode_to_one_image(self, monkeypatch, shape, shown):
        # A video latent of batch 1 decodes to several frames: refuse it at
        # once, or the images would outnumber the labels.
        fakes = FakeComfy(monkeypatch, shapes={2: shape})
        with pytest.raises(ValueError, match=f"'epoch 1'.*{shown}"):
            render_tiles(TILES, settings(FakeModel()))
        assert len(fakes.sampled) == 2

    def test_a_latent_batch_is_refused_before_sampling(self, comfy_fakes):
        latent = {"samples": torch.zeros(2, 4, 1, 1)}
        with pytest.raises(ValueError, match="batch size 1"):
            render_tiles(TILES, settings(FakeModel(), latent=latent))
        assert comfy_fakes.sampled == []


class TestNodeRun:
    def test_batch_size_and_labels_match_count(self, comfy, comfy_fakes):
        run = comfy.models / "loras" / "run"
        run.mkdir(parents=True)
        for n in (1, 2):
            (run / f"my-character-{n:06d}.safetensors").write_bytes(bytes([n]))
        model = FakeModel()
        images, labels, count = KikoLoraFolderSamplerNode().sample(
            model, "V", "P", "N", {"samples": torch.zeros(1, 4, 1, 1)},
            7, 8, 1.0, "euler", "simple", 1.0, "run", 1.0, 1, True, "epoch",
        )  # fmt: skip
        assert count == 3
        assert images.shape[0] == count
        assert labels.splitlines() == ["no LoRA", "epoch 1", "epoch 2"]
        assert model.patches == []
