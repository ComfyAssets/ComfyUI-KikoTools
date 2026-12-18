"""The sampling loop, with the comfy modules replaced by recording fakes."""

import os
import re
import sys
import types
import weakref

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


def tile_value(model_path, positive):
    """What the fake decodes to: model code * 100 + prompt number.

    The model code is the file stem's number (m-10 -> 10) or its letter's
    place (a -> 1), the prompt number that of "P3" -> 3.
    """
    stem = os.path.basename(model_path).split(".")[0]
    digits = re.sub(r"\D", "", stem)
    model = int(digits) if digits else ord(stem[0]) - ord("a") + 1
    return model * 100 + int(positive[1:])


def tile_values(batch):
    """The value of each tile in an IMAGE batch, in batch order."""
    return [int(tile[0, 0, 0]) for tile in batch]


class FakeState:
    """A per-sample ModelState: it holds the model until it is released."""

    def __init__(self, model):
        self.sentinel = model

    def release(self):
        self.sentinel = None


class FakeComfy:
    """comfy.utils, comfy.sd, comfy.model_management, nodes and nodes_slg."""

    def __init__(self, monkeypatch, legacy=False):
        self.calls = []
        self.fail = {}  # step -> exception
        self.interrupt_at = None
        self.shapes = {}
        self.sizes = {}
        self.loaded = ["vae"]  # what current_loaded_models holds, by name
        self.ephemeral = []  # comfy.model_management.EPHEMERAL_MODELS
        self.models = []  # a weak reference to every model made
        self.alive_at_load = []  # models of earlier files still alive, per load
        self.held_at_load = []  # unreleased states, per load
        mm = types.ModuleType("comfy.model_management")
        self.mm = mm
        mm.InterruptProcessingException = Interrupted
        mm.throw_exception_if_processing_interrupted = self.check
        for name in ("cleanup_models", "soft_empty_cache"):
            setattr(mm, name, lambda n=name: self.calls.append((n,)))
        mm.unload_all_models = self.unload_all_models
        if not legacy:  # an older ComfyUI has none of these
            mm.register_ephemeral_model = self.ephemeral.append
            mm.unload_model_and_clones = self.unload_model_and_clones
            mm.cleanup_ephemeral_models = self.cleanup_ephemeral_models
            mm.is_oom = self.is_oom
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

    # As core's ACCELERATOR_ERROR: RuntimeError only where torch has no
    # AcceleratorError. A test sets it to RuntimeError to model older torch.
    accelerator_error = getattr(torch, "AcceleratorError", RuntimeError)

    def is_oom(self, error):
        """As core's: the OOM type, or an accelerator error coded or saying so."""
        if isinstance(error, torch.cuda.OutOfMemoryError):
            return True
        return isinstance(error, self.accelerator_error) and (
            getattr(error, "error_code", None) == 2
            or "out of memory" in str(error).lower()
        )

    def _maybe_fail(self, step):
        if step in self.fail:
            raise self.fail[step]

    def check(self):
        loads = sum(1 for call in self.calls if call[0] == "load")
        if self.interrupt_at is not None and loads >= self.interrupt_at:
            raise Interrupted()

    def _model(self, name, patches=()):
        model = FakeModel(name, patches)
        self.models.append(weakref.ref(model))
        return model

    def unload_all_models(self):
        self.calls.append(("unload_all_models",))
        self.loaded.clear()

    def unload_model_and_clones(
        self, model, unload_additional_models=True, all_devices=False
    ):
        self.calls.append(("unload_model_and_clones", model.name, all_devices))
        self.loaded[:] = [name for name in self.loaded if name != model.name]

    def cleanup_ephemeral_models(self):
        self.calls.append(("cleanup_ephemeral_models",))
        while self.ephemeral:
            self.ephemeral.pop().release()

    def load_diffusion_model(self, path, model_options=None):
        self.calls.append(("load", path, model_options))
        alive = [ref() for ref in self.models if ref() is not None]
        self.alive_at_load.append([model.name for model in alive])
        self.held_at_load.append([s for s in self.ephemeral if s.sentinel is not None])
        self._maybe_fail("load")
        return self._model(path)

    def load_torch_file(self, path, safe_load=False, return_metadata=False):
        self.calls.append(("lora file", path, safe_load, return_metadata))
        return {"lora": path}, {"meta": path}

    def load_lora_for_models(self, model, clip, lora, strength, strength_clip, **kw):
        self.calls.append(("lora", model.name, clip, strength, strength_clip, kw))
        return self._model(model.name, model.patches + [lora["lora"]]), None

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
            result=(self._model(model.name, model.patches + ["slg"]),)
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
        if model.name not in self.loaded:
            self.loaded.append(model.name)
        register = getattr(self.mm, "register_ephemeral_model", None)
        if register is not None:
            register(FakeState(model))
        return ({"samples": (model.name, rest[0])},)

    def decode(self, vae, latent):
        key = latent["samples"]
        self.calls.append(("decode", key))
        height, width = self.sizes.get(key[0], (8, 8))
        shape = self.shapes.get(key, (1, height, width, 3))
        return (torch.full(shape, float(tile_value(*key))),)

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
THREE = [plan("a"), plan("b"), plan("c")]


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
        unload = [
            "cleanup_ephemeral_models",
            "unload_model_and_clones",
            "cleanup_models",
            "soft_empty_cache",
        ]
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

    def test_each_batch_holds_its_prompt_in_model_order(self, comfy_fakes):
        out = render_models(THREE, inputs(positives=("P1", None, "P3", "P4")))
        assert tile_values(out[0]) == [101, 201, 301]
        assert tile_values(out[2]) == [103, 203, 303]
        assert tile_values(out[3]) == [104, 204, 304]

    def test_a_tile_that_is_not_one_image_names_model_and_prompt(self, comfy_fakes):
        comfy_fakes.shapes[("/k/b.safetensors", "P2")] = (2, 8, 8, 3)
        with pytest.raises(ValueError, match=r"K/b.safetensors.*positive_2"):
            render_models(PLANS, inputs(positives=("P1", "P2", None, None)))
        assert comfy_fakes.names()[-3:] == [
            "unload_model_and_clones",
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


class TestUnload:
    def test_only_the_model_and_its_clones_on_every_device(self, comfy_fakes):
        render_models(PLANS, inputs(lora="/l/c", skip=("22", "")))
        unloads = [c for c in comfy_fakes.calls if c[0].startswith("unload")]
        assert unloads == [
            ("unload_model_and_clones", "/k/a.safetensors", True),
            ("unload_model_and_clones", "/k/b.safetensors", True),
        ]
        assert comfy_fakes.loaded == ["vae"]

    def test_the_previous_model_is_gone_at_the_next_load(self, comfy_fakes):
        render_models(PLANS, inputs(lora="/l/c", skip=("22", "")))
        assert comfy_fakes.alive_at_load == [[], []]
        assert len(comfy_fakes.models) == 6  # loaded, LoRA, SLG per file

    def test_nothing_is_evicted_when_loading_fails(self, comfy_fakes):
        comfy_fakes.fail["load"] = OSError("bad header")
        with pytest.raises(RuntimeError):
            render_models(PLANS, inputs())
        assert comfy_fakes.names() == [
            "load",
            "cleanup_ephemeral_models",
            "cleanup_models",
            "soft_empty_cache",
        ]
        assert comfy_fakes.loaded == ["vae"]

    def test_an_older_comfy_unloads_everything(self, monkeypatch):
        fakes = FakeComfy(monkeypatch, legacy=True)
        render_models(PLANS, inputs())
        assert fakes.names().count("unload_all_models") == 2
        assert fakes.alive_at_load == [[], []]


class TestEphemeralStates:
    def test_released_after_each_model_before_the_next_load(self, comfy_fakes):
        render_models(PLANS, inputs(positives=("P1", "P2", None, None)))
        assert comfy_fakes.held_at_load == [[], []]
        assert comfy_fakes.ephemeral == []

    def test_released_before_unloading(self, comfy_fakes):
        render_models(PLANS[:1], inputs())
        names = comfy_fakes.names()
        assert names.index("cleanup_ephemeral_models") > names.index("decode")
        assert names.index("cleanup_ephemeral_models") < names.index("cleanup_models")

    def test_released_when_sampling_fails(self, comfy_fakes):
        comfy_fakes.fail["sample"] = OSError("bad")
        with pytest.raises(RuntimeError):
            render_models(PLANS, inputs())
        assert "cleanup_ephemeral_models" in comfy_fakes.names()

    def test_an_older_comfy_without_them_still_runs(self, monkeypatch):
        fakes = FakeComfy(monkeypatch, legacy=True)
        render_models(PLANS, inputs())
        assert "cleanup_ephemeral_models" not in fakes.names()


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


needs_accelerator_error = pytest.mark.skipif(
    not hasattr(torch, "AcceleratorError"), reason="torch has no AcceleratorError"
)


class TestOutOfMemory:
    """An OOM reaches ComfyUI as itself, so its own OOM handling runs."""

    def _assert_raised_as_itself(self, fakes, oom):
        message = str(oom)
        with pytest.raises(type(oom)) as caught:
            render_models(PLANS, inputs())
        assert caught.value is oom
        assert "K/a.safetensors" in str(caught.value)
        assert message in str(caught.value)
        assert fakes.names().count("load") == 1  # the next model never loads
        assert fakes.names()[-1] == "soft_empty_cache"  # cleanup ran
        return caught.value

    @pytest.mark.parametrize("step", ["load", "sample"])
    def test_core_still_recognizes_it(self, comfy_fakes, step):
        oom = torch.cuda.OutOfMemoryError("CUDA out of memory")
        comfy_fakes.fail[step] = oom
        raised = self._assert_raised_as_itself(comfy_fakes, oom)
        assert comfy_fakes.is_oom(raised)

    @needs_accelerator_error
    @pytest.mark.parametrize(
        "message, code",
        [("CUDA error: Out Of Memory", None), ("CUDA error: code 2", 2)],
        ids=["message", "error_code"],
    )
    def test_an_accelerator_oom_core_recognizes_is_not_wrapped(
        self, comfy_fakes, message, code
    ):
        oom = torch.AcceleratorError(message)
        if code is not None:
            oom.error_code = code
        comfy_fakes.fail["sample"] = oom
        raised = self._assert_raised_as_itself(comfy_fakes, oom)
        assert comfy_fakes.is_oom(raised)
        assert getattr(raised, "error_code", None) == code
        assert "unload_model_and_clones" in comfy_fakes.names()

    @needs_accelerator_error
    def test_a_plain_runtime_error_is_wrapped_where_torch_has_accelerator_error(
        self, comfy_fakes
    ):
        cause = RuntimeError("CUDA error: out of memory")  # not the class core checks
        comfy_fakes.fail["sample"] = cause
        with pytest.raises(RuntimeError, match="Model Folder Sampler") as caught:
            render_models(PLANS, inputs())
        assert caught.value.__cause__ is cause

    def test_older_torch_falls_back_to_runtime_error(self, comfy_fakes):
        comfy_fakes.accelerator_error = RuntimeError  # torch without AcceleratorError
        oom = RuntimeError("CUDA error: out of memory")
        comfy_fakes.fail["sample"] = oom
        raised = self._assert_raised_as_itself(comfy_fakes, oom)
        assert comfy_fakes.is_oom(raised)
        assert "unload_model_and_clones" in comfy_fakes.names()

    def test_an_older_comfy_without_is_oom_checks_the_type(self, monkeypatch):
        fakes = FakeComfy(monkeypatch, legacy=True)
        oom = torch.cuda.OutOfMemoryError("CUDA out of memory")
        fakes.fail["sample"] = oom
        self._assert_raised_as_itself(fakes, oom)
        assert "unload_all_models" in fakes.names()

    def test_an_older_comfy_still_wraps_other_runtime_errors(self, monkeypatch):
        fakes = FakeComfy(monkeypatch, legacy=True)
        cause = RuntimeError("CUDA error: out of memory")  # no is_oom to say so
        fakes.fail["sample"] = cause
        with pytest.raises(RuntimeError, match="Model Folder Sampler") as caught:
            render_models(PLANS, inputs())
        assert caught.value.__cause__ is cause

    def test_the_file_is_logged_when_the_message_cannot_change(
        self, comfy_fakes, caplog
    ):
        class Fixed(torch.cuda.OutOfMemoryError):
            def __str__(self):
                return "CUDA out of memory"

        oom = Fixed()
        comfy_fakes.fail["sample"] = oom
        with caplog.at_level("ERROR"), pytest.raises(Fixed) as caught:
            render_models(PLANS, inputs())
        assert caught.value is oom
        assert "K/a.safetensors" in caplog.text

    def test_the_file_is_logged_when_args_are_read_only(self, comfy_fakes, caplog):
        class ReadOnly(torch.cuda.OutOfMemoryError):
            @property
            def args(self):
                return ("CUDA out of memory",)

            @args.setter
            def args(self, value):
                raise AttributeError("read-only")

        oom = ReadOnly("CUDA out of memory")
        comfy_fakes.fail["sample"] = oom
        with caplog.at_level("ERROR"), pytest.raises(ReadOnly) as caught:
            render_models(PLANS, inputs())
        assert caught.value is oom
        assert "K/a.safetensors" in caplog.text
