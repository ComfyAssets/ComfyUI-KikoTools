"""The sampling loop, with the comfy modules replaced by recording fakes."""

import sys
import types

import pytest
import torch

from kikotools.tools.xyz_helpers.model_folder_sampler.logic import (
    ModelFile,
    ModelPlan,
    Settings,
)
from kikotools.tools.xyz_helpers.model_folder_sampler.sampling import (
    SampleInputs,
    SkipLayers,
    model_options,
    render_models,
)


class Interrupted(BaseException):
    """Stands in for comfy.model_management.InterruptProcessingException."""


class FakeModel:
    def __init__(self, name, patches=()):
        self.name, self.patches = name, list(patches)


class FakeComfy:
    """comfy.utils, comfy.sd, comfy.model_management, nodes and nodes_slg."""

    def __init__(self, monkeypatch):
        self.calls = []
        self.fail = {}  # step -> exception
        self.interrupt_at = None
        self.shapes = {}
        self.sizes = {}
        mm = types.ModuleType("comfy.model_management")
        mm.InterruptProcessingException = Interrupted
        mm.throw_exception_if_processing_interrupted = self.check
        for name in ("unload_all_models", "cleanup_models", "soft_empty_cache"):
            setattr(mm, name, lambda n=name: self.calls.append((n,)))
        utils = types.ModuleType("comfy.utils")
        utils.load_torch_file = self.load_torch_file
        sd = types.ModuleType("comfy.sd")
        sd.load_diffusion_model = self.load_diffusion_model
        sd.load_lora_for_models = self.load_lora_for_models
        nodes = types.ModuleType("nodes")
        nodes.common_ksampler = self.common_ksampler
        nodes.VAEDecode = lambda: types.SimpleNamespace(decode=self.decode)
        slg = types.ModuleType("comfy_extras.nodes_slg")
        slg.SkipLayerGuidanceDiTSimple = types.SimpleNamespace(execute=self.slg)
        package = types.ModuleType("comfy")
        package.utils, package.sd, package.model_management = utils, sd, mm
        extras = types.ModuleType("comfy_extras")
        extras.nodes_slg = slg
        for name, module in {
            "comfy": package,
            "comfy.utils": utils,
            "comfy.sd": sd,
            "comfy.model_management": mm,
            "nodes": nodes,
            "comfy_extras": extras,
            "comfy_extras.nodes_slg": slg,
        }.items():
            monkeypatch.setitem(sys.modules, name, module)

    def _maybe_fail(self, step):
        if step in self.fail:
            raise self.fail[step]

    def check(self):
        loads = sum(1 for call in self.calls if call[0] == "load")
        if self.interrupt_at is not None and loads >= self.interrupt_at:
            raise Interrupted()

    def load_diffusion_model(self, path, model_options=None):
        self.calls.append(("load", path, model_options))
        self._maybe_fail("load")
        return FakeModel(path)

    def load_torch_file(self, path, safe_load=False, return_metadata=False):
        self.calls.append(("lora file", path, safe_load, return_metadata))
        return {"lora": path}, {"meta": path}

    def load_lora_for_models(self, model, clip, lora, strength, strength_clip, **kw):
        self.calls.append(("lora", model.name, clip, strength, strength_clip, kw))
        return FakeModel(model.name, model.patches + [lora["lora"]]), None

    def slg(
        self, model, start_percent, end_percent, double_layers="", single_layers=""
    ):
        self.calls.append(
            (
                "slg",
                model.name,
                start_percent,
                end_percent,
                double_layers,
                single_layers,
            )
        )
        return types.SimpleNamespace(
            result=(FakeModel(model.name, model.patches + ["slg"]),)
        )

    def common_ksampler(self, model, seed, steps, cfg, sampler, scheduler, *rest, **kw):
        self.calls.append(
            (
                "sample",
                model.name,
                tuple(model.patches),
                seed,
                steps,
                cfg,
                sampler,
                scheduler,
                rest,
                kw,
            )
        )
        self._maybe_fail("sample")
        return ({"samples": (model.name, rest[0])},)

    def decode(self, vae, latent):
        key = latent["samples"]
        self.calls.append(("decode", key))
        height, width = self.sizes.get(key[0], (8, 8))
        shape = self.shapes.get(key, (1, height, width, 3))
        return (torch.zeros(shape),)

    def names(self):
        return [call[0] for call in self.calls]


@pytest.fixture
def comfy_fakes(monkeypatch):
    return FakeComfy(monkeypatch)


def plan(name, steps=8, cfg=1.0, sampler="euler", scheduler="simple"):
    file = ModelFile(f"K/{name}.safetensors", f"/k/{name}.safetensors")
    return ModelPlan(file, Settings(steps, cfg, sampler, scheduler), name, "")


def inputs(positives=("P1", None, None, None), lora=None, skip=("", ""), **kw):
    args = dict(
        vae="V",
        positives=list(positives),
        negative="N",
        latent={"samples": torch.zeros(1, 4, 1, 1)},
        seed=7,
        denoise=0.9,
        weight_dtype="default",
        lora_path=lora,
        lora_strength=0.8,
        skip_layers=SkipLayers(skip[0], skip[1], 0.0, 0.5),
    )
    args.update(kw)
    return SampleInputs(**args)


PLANS = [plan("a", steps=4, cfg=2.0, sampler="er_sde", scheduler="beta"), plan("b")]


class TestModelOptions:
    @pytest.mark.parametrize(
        "dtype, options",
        [
            ("default", {}),
            ("fp8_e4m3fn", {"dtype": torch.float8_e4m3fn}),
            (
                "fp8_e4m3fn_fast",
                {"dtype": torch.float8_e4m3fn, "fp8_optimizations": True},
            ),
            ("fp8_e5m2", {"dtype": torch.float8_e5m2}),
        ],
    )
    def test_as_unet_loader_builds_them(self, dtype, options):
        assert model_options(dtype) == options


class TestOrder:
    def test_one_load_per_model_for_all_prompts_then_unload(self, comfy_fakes):
        render_models(PLANS, inputs(positives=("P1", "P2", None, "P4")))
        unload = ["unload_all_models", "cleanup_models", "soft_empty_cache"]
        per_model = ["load"] + ["sample", "decode"] * 3 + unload
        assert comfy_fakes.names() == per_model * 2
        loads = [call[1] for call in comfy_fakes.calls if call[0] == "load"]
        assert loads == ["/k/a.safetensors", "/k/b.safetensors"]

    def test_weight_dtype_reaches_the_loader(self, comfy_fakes):
        render_models(PLANS[:1], inputs(weight_dtype="fp8_e5m2"))
        assert comfy_fakes.calls[0][2] == {"dtype": torch.float8_e5m2}

    def test_each_model_samples_with_its_own_settings(self, comfy_fakes):
        render_models(PLANS, inputs())
        sampled = [c for c in comfy_fakes.calls if c[0] == "sample"]
        assert [c[3:8] for c in sampled] == [
            (7, 4, 2.0, "er_sde", "beta"),
            (7, 8, 1.0, "euler", "simple"),
        ]
        assert sampled[0][8][:2] == ("P1", "N")
        assert sampled[0][9] == {"denoise": 0.9}


class TestPatches:
    def test_no_lora_and_no_slg_by_default(self, comfy_fakes):
        render_models(PLANS, inputs())
        assert "lora" not in comfy_fakes.names()
        assert "slg" not in comfy_fakes.names()
        sampled = [c for c in comfy_fakes.calls if c[0] == "sample"]
        assert all(c[2] == () for c in sampled)

    def test_lora_model_only_on_every_model(self, comfy_fakes):
        render_models(PLANS, inputs(lora="/l/c.safetensors"))
        loras = [c for c in comfy_fakes.calls if c[0] == "lora"]
        assert [c[1:5] for c in loras] == [
            ("/k/a.safetensors", None, 0.8, 0),
            ("/k/b.safetensors", None, 0.8, 0),
        ]
        assert loras[0][5] == {"lora_metadata": {"meta": "/l/c.safetensors"}}
        files = [c for c in comfy_fakes.calls if c[0] == "lora file"]
        assert files[0][1:] == ("/l/c.safetensors", True, True)
        sampled = [c for c in comfy_fakes.calls if c[0] == "sample"]
        assert all(c[2] == ("/l/c.safetensors",) for c in sampled)

    def test_strength_zero_skips_the_lora(self, comfy_fakes):
        render_models(PLANS, inputs(lora="/l/c.safetensors", lora_strength=0.0))
        assert "lora file" not in comfy_fakes.names()

    def test_slg_when_a_layer_field_is_set(self, comfy_fakes):
        render_models(PLANS, inputs(lora="/l/c", skip=("22", "")))
        slg = [c for c in comfy_fakes.calls if c[0] == "slg"]
        assert [c[1:] for c in slg] == [
            ("/k/a.safetensors", 0.0, 0.5, "", "22"),
            ("/k/b.safetensors", 0.0, 0.5, "", "22"),
        ]
        sampled = [c for c in comfy_fakes.calls if c[0] == "sample"]
        assert all(c[2] == ("/l/c", "slg") for c in sampled)

    def test_double_layers_alone_turn_it_on(self, comfy_fakes):
        render_models(PLANS[:1], inputs(skip=(" ", "7, 8")))
        slg = [c for c in comfy_fakes.calls if c[0] == "slg"]
        assert slg[0][4:] == ("7, 8", " ")


class TestOutputs:
    def test_one_batch_per_connected_prompt_none_for_the_rest(self, comfy_fakes):
        out = render_models(PLANS, inputs(positives=("P1", None, "P3", None)))
        assert out[1] is None and out[3] is None
        assert out[0].shape == (2, 8, 8, 3) and out[2].shape == (2, 8, 8, 3)

    def test_a_tile_that_is_not_one_image_names_model_and_prompt(self, comfy_fakes):
        comfy_fakes.shapes[("/k/b.safetensors", "P2")] = (2, 8, 8, 3)
        with pytest.raises(ValueError, match=r"K/b.safetensors.*positive_2"):
            render_models(PLANS, inputs(positives=("P1", "P2", None, None)))
        assert comfy_fakes.names()[-3:] == [
            "unload_all_models",
            "cleanup_models",
            "soft_empty_cache",
        ]

    def test_different_sizes_name_both_models(self, comfy_fakes):
        comfy_fakes.sizes["/k/b.safetensors"] = (16, 8)
        with pytest.raises(ValueError, match=r"K/a.safetensors.*K/b.safetensors"):
            render_models(PLANS, inputs())

    def test_latent_batch_must_be_one(self, comfy_fakes):
        latent = {"samples": torch.zeros(2, 4, 1, 1)}
        with pytest.raises(ValueError, match="batch size 1, not 2"):
            render_models(PLANS, inputs(latent=latent))
        assert comfy_fakes.calls == []


class TestErrors:
    def test_cancel_is_checked_before_each_model(self, comfy_fakes):
        comfy_fakes.interrupt_at = 1
        with pytest.raises(Interrupted):
            render_models(PLANS, inputs())
        assert [c[0] for c in comfy_fakes.calls].count("load") == 1
        assert comfy_fakes.names()[-1] == "soft_empty_cache"

    @pytest.mark.parametrize("step", ["load", "sample"])
    def test_a_failure_names_the_file_and_keeps_the_cause(self, comfy_fakes, step):
        cause = OSError("bad header")
        comfy_fakes.fail[step] = cause
        with pytest.raises(RuntimeError, match="K/a.safetensors") as caught:
            render_models(PLANS, inputs())
        assert caught.value.__cause__ is cause
        assert "bad header" in str(caught.value)
        assert comfy_fakes.names()[-1] == "soft_empty_cache"

    def test_an_interrupt_while_sampling_is_not_wrapped(self, comfy_fakes):
        comfy_fakes.fail["sample"] = Interrupted()
        with pytest.raises(Interrupted):
            render_models(PLANS, inputs())
