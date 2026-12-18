"""The LoRA Folder Sampler node's interface: inputs, outputs, registration, errors."""

import os

import pytest

from kikotools import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from kikotools.tools.xyz_helpers.lora_folder_sampler import KikoLoraFolderSamplerNode
from kikotools.tools.xyz_helpers.lora_folder_sampler import node as node_module

REQUIRED = [
    "model",
    "vae",
    "positive",
    "negative",
    "latent",
    "seed",
    "steps",
    "cfg",
    "sampler_name",
    "scheduler",
    "denoise",
    "folder",
    "strength",
    "every",
    "include_base",
    "label_prefix",
]


def inputs():
    return KikoLoraFolderSamplerNode.INPUT_TYPES()


def run(folder="run", every=1, include_base=True, prefix="epoch", **extra):
    return KikoLoraFolderSamplerNode().sample(
        model="M",
        vae="V",
        positive="P",
        negative="N",
        latent={"samples": None},
        seed=1,
        steps=8,
        cfg=1.0,
        sampler_name="euler",
        scheduler="simple",
        denoise=1.0,
        folder=folder,
        strength=1.0,
        every=every,
        include_base=include_base,
        label_prefix=prefix,
        **extra,
    )


@pytest.fixture
def run_folder(comfy):
    run = comfy.models / "loras" / "run"
    run.mkdir(parents=True)
    for n in (1, 2, 3):
        (run / f"my-character-{n:06d}.safetensors").write_bytes(bytes([n]))
    (run / "my-character.safetensors").write_bytes(bytes([3]))
    return run


@pytest.fixture
def rendered(monkeypatch):
    """Record the tiles handed to the renderer instead of sampling them."""
    seen = {}

    def fake_render(tiles, settings):
        seen["tiles"], seen["settings"] = tiles, settings
        return f"{len(tiles)} images"

    monkeypatch.setattr(node_module, "render_tiles", fake_render)
    return seen


class TestInterface:
    def test_registered(self):
        assert NODE_CLASS_MAPPINGS["KikoLoraFolderSampler"] is (
            KikoLoraFolderSamplerNode
        )
        assert (
            NODE_DISPLAY_NAME_MAPPINGS["KikoLoraFolderSampler"]
            == "Kiko LoRA Folder Sampler"
        )

    def test_inputs_in_order(self):
        assert list(inputs()["required"]) == REQUIRED
        assert list(inputs()["optional"]) == ["include_pattern", "exclude_pattern"]

    def test_every_input_has_a_tooltip(self):
        for group in inputs().values():
            for name, spec in group.items():
                assert spec[1].get("tooltip"), name

    def test_outputs(self):
        node = KikoLoraFolderSamplerNode
        assert node.RETURN_TYPES == ("IMAGE", "STRING", "INT")
        assert node.RETURN_NAMES == ("images", "labels", "count")
        assert len(node.OUTPUT_TOOLTIPS) == 3
        assert node.FUNCTION == "sample"
        assert node.CATEGORY == "🫶 ComfyAssets/🧰 xyz-helpers"

    def test_defaults(self):
        req = inputs()["required"]
        assert req["strength"][1]["default"] == 1.0
        assert req["every"][1]["default"] == 1
        assert req["every"][1]["min"] == 1
        assert req["include_base"][1]["default"] is True
        assert req["label_prefix"][1]["default"] == "epoch"
        assert req["folder"][0] == "STRING"


class TestRun:
    def test_labels_and_count(self, run_folder, rendered):
        images, labels, count = run()
        assert labels.splitlines() == ["no LoRA", "epoch 1", "epoch 2", "epoch 3"]
        assert count == 4
        assert images == "4 images"
        assert rendered["tiles"][0].path is None

    def test_every_nth_without_base(self, run_folder, rendered):
        _, labels, count = run(every=2, include_base=False, prefix="step")
        assert labels.splitlines() == ["step 2", "step 3"]
        assert count == 2

    def test_settings_are_passed_on(self, run_folder, rendered):
        run()
        settings = rendered["settings"]
        assert (settings.model, settings.vae, settings.strength) == ("M", "V", 1.0)
        assert (settings.seed, settings.steps, settings.cfg) == (1, 8, 1.0)
        assert (settings.sampler_name, settings.scheduler) == ("euler", "simple")
        assert (settings.positive, settings.negative) == ("P", "N")
        assert settings.denoise == 1.0

    def test_patterns(self, run_folder, rendered):
        _, labels, _ = run(include_base=False, exclude_pattern="00000[12]")
        assert labels.splitlines() == ["epoch 3"]

    def test_an_empty_folder_says_so(self, comfy, rendered):
        (comfy.models / "loras" / "empty").mkdir(parents=True)
        with pytest.raises(ValueError, match="No LoRA files"):
            run(folder="empty")
        assert rendered == {}


class TestIsChanged:
    def test_same_listing_same_hash(self, run_folder):
        one = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")
        assert one == KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")

    def test_a_new_file_changes_it(self, run_folder):
        before = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")
        (run_folder / "my-character-000004.safetensors").write_bytes(b"4")
        assert before != KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")

    def test_patterns_count(self, run_folder):
        all_files = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")
        some = KikoLoraFolderSamplerNode.IS_CHANGED(
            folder="run", include_pattern="000001"
        )
        assert all_files != some

    def test_a_bad_regex_does_not_raise(self, run_folder):
        assert KikoLoraFolderSamplerNode.IS_CHANGED(folder="run", include_pattern="(")

    def test_any_error_reruns_so_sample_can_report_it(self, run_folder, monkeypatch):
        def broken(*args):
            raise OSError("disk went away")

        monkeypatch.setattr(node_module, "list_candidates", broken)
        value = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")
        assert value != value  # NaN: never equal, so the node runs again

    def test_a_changed_mtime_changes_it(self, run_folder):
        target = run_folder / "my-character-000002.safetensors"
        before = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")
        stat = target.stat()
        os.utime(target, (stat.st_atime, stat.st_mtime + 60))
        assert before != KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")

    def test_a_linked_folder_reruns_without_scanning(self, run_folder, monkeypatch):
        # ComfyUI passes None for a linked input to IS_CHANGED: an unknown
        # folder cannot be hashed, so the node must run.
        scans = []
        monkeypatch.setattr(
            node_module, "list_candidates", lambda *args: scans.append(args) or []
        )
        first = KikoLoraFolderSamplerNode.IS_CHANGED(folder=None)
        second = KikoLoraFolderSamplerNode.IS_CHANGED(folder=None)
        assert scans == []
        assert first != first and second != second

    @pytest.mark.parametrize("linked", ["include_pattern", "exclude_pattern"])
    def test_a_linked_pattern_hashes_every_file(self, run_folder, linked):
        # An unknown pattern counts as no filter: the stamp covers a superset
        # of what the run can match, and ancestry covers the pattern itself.
        stamp = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run", **{linked: None})
        assert stamp == KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")
        assert stamp == KikoLoraFolderSamplerNode.IS_CHANGED(
            folder="run", **{linked: None}
        )

    @pytest.mark.parametrize("linked", ["include_pattern", "exclude_pattern"])
    def test_a_linked_pattern_follows_a_new_file(self, run_folder, linked):
        before = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run", **{linked: None})
        (run_folder / "my-character-000004.safetensors").write_bytes(b"4")
        after = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run", **{linked: None})
        assert before != after

    @pytest.mark.parametrize("linked", ["include_pattern", "exclude_pattern"])
    def test_a_linked_pattern_follows_an_mtime(self, run_folder, linked):
        target = run_folder / "my-character-000002.safetensors"
        before = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run", **{linked: None})
        stat = target.stat()
        os.utime(target, (stat.st_atime, stat.st_mtime + 60))
        after = KikoLoraFolderSamplerNode.IS_CHANGED(folder="run", **{linked: None})
        assert before != after

    def test_a_linked_pattern_keeps_the_other_one(self, run_folder):
        some = KikoLoraFolderSamplerNode.IS_CHANGED(
            folder="run", include_pattern="000001", exclude_pattern=None
        )
        assert some == KikoLoraFolderSamplerNode.IS_CHANGED(
            folder="run", include_pattern="000001"
        )
        assert some != KikoLoraFolderSamplerNode.IS_CHANGED(folder="run")

    def test_a_file_gone_meanwhile_still_hashes(self, tmp_path):
        assert node_module._mtime(str(tmp_path / "gone.safetensors")) == -1.0
