"""Which models a Model Folder Sampler run renders, their settings and labels."""

import json

import pytest

from kikotools.base.allowed_folders import FolderNotAllowedError
from kikotools.tools.model_settings import node as settings_node
from kikotools.tools.xyz_helpers.model_folder_sampler.logic import (
    ModelFile,
    ModelPlan,
    Settings,
    format_cfg,
    label_for,
    list_models,
    lookup_name,
    plan_models,
    settings_report,
)

FALLBACKS = Settings(8, 1.0, "euler", "simple")
SIDECAR = {"civitai": {"images": [{"meta": {"steps": 12, "cfgScale": 2.5}}] * 2}}


@pytest.fixture
def models(comfy):
    root = comfy.models / "diffusion_models"
    folder = root / "Krea2"
    (folder / "old").mkdir(parents=True)
    for name in ("b-v10", "b-v2", "a"):
        (folder / f"{name}.safetensors").write_bytes(b"x")
    (folder / "old" / "c.safetensors").write_bytes(b"x")
    (folder / "q8.gguf").write_bytes(b"x")
    (folder / "notes.txt").write_text("x")
    return folder


@pytest.fixture
def no_central_store(monkeypatch):
    monkeypatch.setattr(settings_node, "lora_manager_sidecar_root", lambda: None)


def names(files):
    return [file.name for file in files]


class TestListModels:
    def test_safetensors_in_natural_order_with_subfolders(self, models):
        listing = list_models("Krea2", "", "")
        assert names(listing.models) == [
            "Krea2/a.safetensors",
            "Krea2/b-v2.safetensors",
            "Krea2/b-v10.safetensors",
            "Krea2/old/c.safetensors",
        ]
        assert listing.models[0].path == str(models / "a.safetensors")

    def test_other_model_formats_are_listed_as_skipped(self, models):
        assert names(list_models("Krea2", "", "").skipped) == ["Krea2/q8.gguf"]

    def test_patterns_apply_to_loaded_and_skipped_files(self, models):
        listing = list_models("Krea2", "b-|q8", "v10")
        assert names(listing.models) == ["Krea2/b-v2.safetensors"]
        assert names(listing.skipped) == ["Krea2/q8.gguf"]
        assert names(list_models("Krea2", "", "q8|old").skipped) == []

    def test_an_allowed_folder_by_its_full_path(self, comfy, tmp_path):
        shared = tmp_path / "shared"
        shared.mkdir()
        (shared / "m.safetensors").write_bytes(b"x")
        comfy.allow(shared)
        listing = list_models(str(shared), "", "")
        assert listing.models == [
            ModelFile("m.safetensors", str(shared / "m.safetensors"))
        ]

    def test_a_folder_that_is_not_allowed(self, comfy, tmp_path):
        with pytest.raises(FolderNotAllowedError):
            list_models(str(tmp_path / "elsewhere"), "", "")

    def test_a_missing_folder_has_no_models(self, comfy):
        assert list_models("missing", "", "") == ([], [])

    @pytest.mark.parametrize("field", ["include_pattern", "exclude_pattern"])
    def test_a_malformed_pattern_names_its_field(self, models, field):
        patterns = {"include_pattern": "", "exclude_pattern": ""}
        patterns[field] = "["
        with pytest.raises(ValueError, match=rf"^{field} '\[' is not a valid regex: "):
            list_models("Krea2", **patterns)

    def test_a_malformed_pattern_fails_before_the_folder_is_checked(self, comfy):
        with pytest.raises(ValueError, match="include_pattern"):
            list_models("/not/allowed", "(", "")

    def test_empty_patterns_are_no_filter(self, models):
        assert list_models("Krea2", "", "") == list_models("Krea2", ".*", "$^")


class TestLabels:
    @pytest.mark.parametrize(
        "cfg, text",
        [(1.0, "1"), (2.5, "2.5"), (3.25, "3.25"), (0.0, "0"), (7.10, "7.1")],
    )
    def test_cfg_without_trailing_zeros(self, cfg, text):
        assert format_cfg(cfg) == text

    def test_prefix_stem_and_settings(self):
        settings = Settings(12, 1.0, "er_sde", "bong_tangent")
        label = label_for("Moss/Moss_Finetune_B.safetensors", "", settings)
        assert label == "Moss_Finetune_B (12 steps, cfg 1, er_sde/bong_tangent)"
        assert label_for("a.safetensors", "krea ", settings).startswith("krea a (")


class FakeLookup:
    def __init__(self, found=None):
        self.calls = []
        self.found = found or {}

    def __call__(self, model, widgets, use, label=None):
        self.calls.append((model, widgets, use, label))
        values = dict(widgets)
        if all(use.values()):
            values.update(self.found.get(label, {}))
        return values, f"{label}\nsteps {values['steps']}"


class TestPlanModels:
    FILES = [ModelFile("K/a.safetensors", "/k/a"), ModelFile("K/b.safetensors", "/k/b")]

    def test_each_model_gets_its_own_settings_and_label(self, comfy):
        lookup = FakeLookup({"K/b.safetensors": {"steps": 4, "cfg": 2.0}})
        plans = plan_models(self.FILES, FALLBACKS, True, "", lookup)
        assert [plan.settings for plan in plans] == [
            FALLBACKS,
            Settings(4, 2.0, "euler", "simple"),
        ]
        assert [plan.label for plan in plans] == [
            "a (8 steps, cfg 1, euler/simple)",
            "b (4 steps, cfg 2, euler/simple)",
        ]
        assert plans[1].info == "K/b.safetensors\nsteps 4"

    def test_the_lookup_gets_the_fallbacks_and_one_switch_for_all(self, comfy):
        lookup = FakeLookup()
        plan_models(self.FILES[:1], FALLBACKS, False, "", lookup)
        model, widgets, use, label = lookup.calls[0]
        assert widgets == {
            "steps": 8,
            "cfg": 1.0,
            "sampler": "euler",
            "scheduler": "simple",
        }
        assert use == dict.fromkeys(widgets, False)
        assert (model, label) == ("/k/a", "K/a.safetensors")

    def test_settings_off_gives_every_model_the_fallbacks(self, comfy):
        lookup = FakeLookup({"K/b.safetensors": {"steps": 4}})
        plans = plan_models(self.FILES, FALLBACKS, False, "", lookup)
        assert {plan.settings for plan in plans} == {FALLBACKS}


class TestLookupName:
    def test_the_name_when_comfy_finds_this_file_by_it(self, comfy, models):
        import folder_paths

        path = str(models / "a.safetensors")
        folder_paths.get_full_path = lambda kind, name: path
        assert (
            lookup_name(ModelFile("Krea2/a.safetensors", path)) == "Krea2/a.safetensors"
        )

    def test_the_path_when_the_name_finds_another_file_or_none(self, comfy, models):
        import folder_paths

        file = ModelFile("a.safetensors", str(models / "a.safetensors"))
        assert lookup_name(file) == file.path
        folder_paths.get_full_path = lambda kind, name: str(models / "b-v2.safetensors")
        assert lookup_name(file) == file.path


class TestRecommendedSettings:
    """The shared lookup, as the sampler calls it (no fakes below the node)."""

    WIDGETS = {"steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}
    USE = dict.fromkeys(WIDGETS, True)

    def test_a_full_path_in_an_allowed_folder(self, comfy, tmp_path, no_central_store):
        shared = tmp_path / "shared"
        shared.mkdir()
        (shared / "m.safetensors").write_bytes(b"x")
        (shared / "m.metadata.json").write_text(json.dumps(SIDECAR))
        comfy.allow(shared)
        values, info = settings_node.recommended_settings(
            str(shared / "m.safetensors"), self.WIDGETS, self.USE, label="m.safetensors"
        )
        assert (values["steps"], values["cfg"]) == (12, 2.5)
        assert info.startswith("m.safetensors\n")
        assert str(tmp_path) not in info

    def test_a_name_relative_to_diffusion_models(self, comfy, models, no_central_store):
        import folder_paths

        (models / "a.metadata.json").write_text(json.dumps(SIDECAR))
        path = str(models / "a.safetensors")
        folder_paths.get_full_path = lambda kind, name: (
            path
            if kind == "diffusion_models" and name == "Krea2/a.safetensors"
            else None
        )
        values, info = settings_node.recommended_settings(
            "Krea2/a.safetensors", self.WIDGETS, self.USE
        )
        assert values["steps"] == 12
        assert info.startswith("Krea2/a.safetensors\n")

    def test_no_sidecar_says_so_and_falls_back(self, comfy, models, no_central_store):
        path = str(models / "a.safetensors")
        values, info = settings_node.recommended_settings(
            path, self.WIDGETS, self.USE, label="a"
        )
        assert values == self.WIDGETS
        assert info.startswith("a: no Civitai info found")


class TestSettingsReport:
    def plan(self, info):
        return ModelPlan(ModelFile("n", "/p"), FALLBACKS, "l", info)

    def test_one_block_per_model_then_the_skipped_files(self):
        report = settings_report(
            [self.plan("a\nsteps 8"), self.plan("b\nsteps 4")],
            [ModelFile("K/q8.gguf", "/k/q8.gguf")],
        )
        assert report == (
            "a\nsteps 8\n\nb\nsteps 4\n\n"
            "Skipped (only .safetensors files are loaded):\n  K/q8.gguf"
        )

    def test_nothing_skipped(self):
        assert settings_report([self.plan("a")], []) == "a"
