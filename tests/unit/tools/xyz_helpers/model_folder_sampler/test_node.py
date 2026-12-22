"""The Model Folder Sampler node's interface: inputs, outputs, registration, cache."""

import math
import os
import sys
import types

import pytest

from kikotools import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from kikotools.tools.model_settings import node as settings_node
from kikotools.tools.model_settings.civitai_cache import write_answer
from kikotools.tools.model_settings.model_hashes import record_hash
from kikotools.tools.xyz_helpers.model_folder_sampler import KikoModelFolderSamplerNode
from kikotools.tools.xyz_helpers.model_folder_sampler import node as node_module

from .test_sampling import FakeComfy, tile_values

# Less than a second, but more than the 100 ns step of NTFS timestamps on Windows.
SUB_SECOND_NS = 1_000

NODE = KikoModelFolderSamplerNode
REQUIRED = [
    "vae",
    "positive_1",
    "negative",
    "latent",
    "seed",
    "folder",
    "weight_dtype",
    "lora_name",
    "lora_strength",
    "steps",
    "cfg",
    "sampler_name",
    "scheduler",
    "denoise",
    "use_model_settings",
]
OPTIONAL = [
    "positive_2",
    "positive_3",
    "positive_4",
    "include_pattern",
    "exclude_pattern",
    "slg_single_layers",
    "slg_double_layers",
    "slg_start",
    "slg_end",
    "label_prefix",
]
OUTPUTS = (
    "images_1",
    "labels_1",
    "images_2",
    "labels_2",
    "images_3",
    "labels_3",
    "images_4",
    "labels_4",
    "count",
    "settings",
)


@pytest.fixture
def folder(comfy, monkeypatch):
    monkeypatch.setattr(settings_node, "lora_manager_sidecar_root", lambda: None)
    path = comfy.models / "diffusion_models" / "Moss"
    path.mkdir(parents=True)
    for name in ("m-2", "m-10"):
        (path / f"{name}.safetensors").write_bytes(b"x")
    (path / "m-q4.gguf").write_bytes(b"x")
    return path


class Blocker:
    """Stands in for comfy_execution.graph_utils.ExecutionBlocker."""

    def __init__(self, message):
        self.message = message

    def __eq__(self, other):
        return isinstance(other, Blocker) and other.message == self.message


@pytest.fixture(autouse=True)
def graph_utils(monkeypatch):
    module = types.ModuleType("comfy_execution.graph_utils")
    module.ExecutionBlocker = Blocker
    package = types.ModuleType("comfy_execution")
    package.graph_utils = module
    monkeypatch.setitem(sys.modules, "comfy_execution", package)
    monkeypatch.setitem(sys.modules, "comfy_execution.graph_utils", module)
    return module


@pytest.fixture
def rendered(monkeypatch):
    """Record what reaches the renderer instead of sampling."""
    seen = {}

    def fake_render(plans, inputs):
        seen["plans"], seen["inputs"] = plans, inputs
        return [
            f"images {n}" if p is not None else None
            for n, p in enumerate(inputs.positives, start=1)
        ]

    monkeypatch.setattr(node_module, "render_models", fake_render)
    return seen


def run(folder="Moss", **extra):
    args = dict(
        vae="V",
        positive_1="P1",
        negative="N",
        latent={"samples": None},
        seed=1,
        folder=folder,
        weight_dtype="default",
        lora_name="None",
        lora_strength=1.0,
        steps=25,
        cfg=2.5,
        sampler_name="euler",
        scheduler="simple",
        denoise=1.0,
        use_model_settings=True,
    )
    args.update(extra)
    return NODE().sample(**args)


class TestInterface:
    def test_registered_with_its_display_name(self):
        assert NODE_CLASS_MAPPINGS["KikoModelFolderSampler"] is NODE
        assert NODE_DISPLAY_NAME_MAPPINGS["KikoModelFolderSampler"] == (
            "Kiko Model Folder Sampler"
        )

    def test_inputs_in_order(self):
        types = NODE.INPUT_TYPES()
        assert list(types["required"]) == REQUIRED
        assert list(types["optional"]) == OPTIONAL

    def test_every_input_has_a_tooltip(self):
        types = NODE.INPUT_TYPES()
        for group in types.values():
            for name, (_, options) in group.items():
                assert options.get("tooltip"), name

    def test_defaults(self):
        types = NODE.INPUT_TYPES()
        required, optional = types["required"], types["optional"]
        assert required["weight_dtype"][0] == [
            "default",
            "fp8_e4m3fn",
            "fp8_e4m3fn_fast",
            "fp8_e5m2",
        ]
        assert required["lora_name"][0][0] == "None"
        assert required["lora_strength"][1]["default"] == 1.0
        assert required["denoise"][1]["default"] == 1.0
        assert required["use_model_settings"][1]["default"] is True
        assert [optional[k][1]["default"] for k in OPTIONAL[5:]] == [
            "",
            "",
            0.0,
            1.0,
            "",
        ]

    def test_lora_names_follow_none(self, comfy):
        import folder_paths

        folder_paths.get_filename_list = lambda kind: ["a.safetensors"]
        assert NODE.INPUT_TYPES()["required"]["lora_name"][0] == [
            "None",
            "a.safetensors",
        ]

    def test_lora_names_without_comfy(self, monkeypatch):
        monkeypatch.setitem(__import__("sys").modules, "folder_paths", None)
        assert NODE.INPUT_TYPES()["required"]["lora_name"][0] == ["None"]

    def test_outputs(self):
        assert NODE.RETURN_NAMES == OUTPUTS
        assert NODE.RETURN_TYPES == ("IMAGE", "STRING") * 4 + ("INT", "STRING")
        assert len(NODE.OUTPUT_TOOLTIPS) == len(OUTPUTS)


class TestSample:
    def test_labels_count_and_settings(self, folder, rendered):
        out = run()
        labels = (
            "m-2 (25 steps, cfg 2.5, euler/simple)\n"
            "m-10 (25 steps, cfg 2.5, euler/simple)"
        )
        assert out[:2] == ("images 1", labels)
        assert out[8] == 2
        blocks = out[9].split("\n\n")
        assert blocks[0].startswith("Moss/m-2.safetensors: no Civitai info found\n")
        assert blocks[1].startswith("Moss/m-10.safetensors: no Civitai info found\n")
        assert len(blocks) == 3
        assert out[9].endswith(
            "Skipped (only .safetensors files are loaded):\n  Moss/m-q4.gguf"
        )

    def test_unconnected_prompts_block_whatever_uses_them(self, folder, rendered):
        out = run(positive_3="P3")
        two = Blocker("positive_2 is not connected; connect it to use images_2")
        four = Blocker("positive_4 is not connected; connect it to use images_4")
        assert out[2:4] == (two, two)
        assert out[4] == "images 3" and out[5] == out[1]
        assert out[6:8] == (four, four)
        assert rendered["inputs"].positives == ["P1", None, "P3", None]

    def test_label_prefix(self, folder, rendered):
        assert run(label_prefix="moss ")[1].startswith("moss m-2 (")

    def test_inputs_reach_the_renderer(self, comfy, folder, rendered):
        import folder_paths

        folder_paths.get_full_path_or_raise = lambda kind, name: f"/{kind}/{name}"
        run(
            lora_name="c.safetensors",
            lora_strength=0.8,
            weight_dtype="fp8_e4m3fn",
            slg_single_layers="22",
            slg_end=0.5,
        )
        inputs = rendered["inputs"]
        assert inputs.lora_path == "/loras/c.safetensors"
        assert inputs.lora_strength == 0.8 and inputs.weight_dtype == "fp8_e4m3fn"
        assert inputs.skip_layers == ("22", "", 0.0, 0.5)
        assert inputs.skip_layers.enabled
        assert [p.file.name for p in rendered["plans"]] == [
            "Moss/m-2.safetensors",
            "Moss/m-10.safetensors",
        ]

    def test_no_lora(self, folder, rendered):
        run()
        assert rendered["inputs"].lora_path is None
        assert not rendered["inputs"].skip_layers.enabled

    def test_no_models_is_an_error(self, folder, rendered):
        with pytest.raises(ValueError, match="No diffusion models"):
            run(exclude_pattern="m-")

    @pytest.mark.parametrize("field", ["include_pattern", "exclude_pattern"])
    def test_a_malformed_pattern_loads_no_model(self, folder, monkeypatch, field):
        fakes = FakeComfy(monkeypatch)
        with pytest.raises(ValueError, match=f"^{field} "):
            run(**{field: "m-("})
        assert fakes.names().count("load") == 0

    def test_a_malformed_pattern_reruns_the_node(self, folder):
        assert math.isnan(NODE.IS_CHANGED(folder="Moss", include_pattern="["))

    def test_a_whole_run_through_comfy(self, folder, monkeypatch):
        fakes = FakeComfy(monkeypatch)
        out = run(positive_2="P2", steps=4)
        assert out[0].shape == (2, 8, 8, 3) and out[2].shape == (2, 8, 8, 3)
        assert out[1] == out[3]
        assert [line.split(" ")[0] for line in out[1].splitlines()] == ["m-2", "m-10"]
        assert out[1].splitlines()[0] == "m-2 (4 steps, cfg 2.5, euler/simple)"
        assert tile_values(out[0]) == [201, 1001]
        assert tile_values(out[2]) == [202, 1002]
        assert isinstance(out[4], Blocker) and out[8] == 2
        assert fakes.names().count("load") == 2


class TestIsChanged:
    def stamp(self, **kwargs):
        return NODE.IS_CHANGED(**{"folder": "Moss", "lora_name": "None", **kwargs})

    def test_same_files_same_stamp(self, folder):
        assert self.stamp() == self.stamp()

    def test_a_new_model_or_skipped_file_changes_it(self, folder):
        before = self.stamp()
        (folder / "m-3.gguf").write_bytes(b"x")
        after_gguf = self.stamp()
        (folder / "m-3.safetensors").write_bytes(b"x")
        assert len({before, after_gguf, self.stamp()}) == 3

    def test_an_edit_with_the_same_mtime_second_changes_it(self, folder):
        path = folder / "m-2.safetensors"
        before = self.stamp()
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + SUB_SECOND_NS))
        assert self.stamp() != before

    def test_a_linked_folder_always_runs(self, folder):
        assert math.isnan(self.stamp(folder=None))

    def test_linked_patterns_count_as_no_filter(self, folder):
        unfiltered = self.stamp()
        linked = self.stamp(include_pattern=None, exclude_pattern=None)
        assert linked == unfiltered == self.stamp()
        assert self.stamp(exclude_pattern="m-10") != unfiltered

    def test_a_folder_that_is_not_allowed_gives_nan(self, folder, tmp_path):
        assert math.isnan(self.stamp(folder=str(tmp_path / "x")))

    def test_the_lora_file_counts(self, comfy, folder):
        import folder_paths

        lora = comfy.models / "loras" / "c.safetensors"
        lora.parent.mkdir()
        lora.write_bytes(b"x")
        folder_paths.get_full_path = lambda kind, name: str(lora)
        before = self.stamp(lora_name="c.safetensors")
        lora.write_bytes(b"xy")
        assert self.stamp(lora_name="c.safetensors") != before
        assert self.stamp(lora_name=None) == self.stamp(lora_name=None)
        folder_paths.get_full_path = lambda kind, name: None
        assert self.stamp(lora_name="gone.safetensors") != before

    def test_a_linked_lora_follows_every_registered_lora(self, comfy, folder):
        import folder_paths

        loras = comfy.models / "loras"
        loras.mkdir()
        for name in ("c.safetensors", "d.safetensors"):
            (loras / name).write_bytes(b"x")
        folder_paths.get_filename_list = lambda kind: (
            ["c.safetensors", "d.safetensors", "gone.safetensors"]
            if kind == "loras"
            else []
        )
        folder_paths.get_full_path = lambda kind, name: (
            str(loras / name) if (loras / name).exists() else None
        )
        before = self.stamp(lora_name=None)
        assert self.stamp(lora_name=None) == before
        assert before != self.stamp(lora_name="None")
        path = loras / "d.safetensors"
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + SUB_SECOND_NS))
        after = self.stamp(lora_name=None)
        assert after != before
        assert self.stamp(lora_name=None) == after

    def test_a_linked_lora_without_comfy_lists_nothing(self, folder, monkeypatch):
        monkeypatch.setitem(sys.modules, "folder_paths", None)
        assert self.stamp(lora_name=None) == self.stamp(lora_name=None)

    def test_the_override_file_counts(self, comfy, folder):
        before = self.stamp()
        overrides = comfy.user / "kikotools" / "model_settings.json"
        overrides.parent.mkdir()
        overrides.write_text("{}")
        assert self.stamp() != before

    def test_a_cached_civitai_answer_of_a_listed_model_counts(self, comfy, folder):
        def looked_up(path, sha):
            record_hash(str(path), os.stat(path), sha, True)
            write_answer(sha, {"description": "Steps: 30"})

        before = self.stamp()
        elsewhere = comfy.base / "other.safetensors"
        elsewhere.write_bytes(b"other")
        looked_up(elsewhere, "cd" * 32)
        assert self.stamp() == before
        model = next(folder.rglob("*.safetensors"))
        looked_up(model, "ab" * 32)
        after = self.stamp()
        assert after != before
        assert self.stamp() == after
        assert self.stamp(use_model_settings=False) != after
