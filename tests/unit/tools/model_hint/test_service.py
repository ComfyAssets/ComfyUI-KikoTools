"""The order of the lookup, and that Civitai is only asked when it has to be."""

import hashlib
import json
import os

import pytest

from kikotools.tools.model_hint import service
from kikotools.tools.model_hint.civitai_client import CivitaiError
from kikotools.tools.model_hint.hashing import Progress
from kikotools.tools.model_hint.service import ModelNotFoundError, look_up
from kikotools.tools.model_settings import node as settings_node
from kikotools.tools.model_settings.civitai_cache import write_answer
from kikotools.tools.model_settings.model_hashes import record_hash, recorded_hash

NAME = "Krea2/a.safetensors"
WEIGHTS = b"weights"
SHA = hashlib.sha256(WEIGHTS).hexdigest()
SIDECAR_SHA = "ab" * 32
ONLINE = {"description": "Recommended: 8 steps, CFG 1, Euler, simple"}


class Civitai:
    def __init__(self):
        self.asked = []
        self.answer = ONLINE

    def __call__(self, sha256):
        self.asked.append(sha256)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def civitai(monkeypatch):
    fake = Civitai()
    monkeypatch.setattr(service, "fetch_by_hash", fake)
    return fake


@pytest.fixture
def model(comfy, monkeypatch):
    import folder_paths

    monkeypatch.setattr(service, "lora_manager_sidecar_root", lambda: None)
    path = comfy.models / "diffusion_models" / "Krea2" / "a.safetensors"
    path.parent.mkdir(parents=True)
    path.write_bytes(WEIGHTS)
    folder_paths.get_full_path = lambda kind, name: (
        str(path) if (kind, name) == ("diffusion_models", NAME) else None
    )
    return path


def write_sidecar(model, **data):
    path = model.with_name("a.metadata.json")
    data = {"sha256": SIDECAR_SHA, "size": model.stat().st_size, **data}
    path.write_text(json.dumps(data))
    stat = model.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def write_override(comfy, **data):
    path = comfy.user / "kikotools" / "model_settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data))


def ask(name=NAME, recheck=False):
    for _ in range(100):
        answer = look_up(name, recheck)
        if answer["status"] == "done":
            return answer
    raise AssertionError("never done")


def values(answer):
    return {field: found["value"] for field, found in answer["settings"].items()}


class TestOrder:
    def test_online_when_nothing_is_known(self, model, civitai):
        answer = ask()
        assert values(answer) == {
            "steps": 8,
            "cfg": 1.0,
            "sampler": "euler",
            "scheduler": "simple",
        }
        assert answer["settings"]["steps"]["origin"] == "Civitai description"
        assert answer["message"] == ""
        assert civitai.asked == [SHA]
        assert values(ask()) == values(answer)
        assert civitai.asked == [SHA]  # from the cache

    def test_a_sidecar_that_names_one_value_is_enough(self, model, civitai):
        write_sidecar(model, civitai={"images": [{"meta": {"steps": 12}}]})
        answer = ask()
        assert values(answer) == {
            "steps": 12,
            "cfg": None,
            "sampler": None,
            "scheduler": None,
        }
        assert answer["settings"]["steps"]["origin"] == "sidecar, example images"
        assert answer["settings"]["cfg"]["origin"] == ""
        assert civitai.asked == []

    def test_the_override_file_is_enough_and_first(self, comfy, model, civitai):
        write_override(comfy, models={"a": {"steps": 5}})
        write_sidecar(model, modelDescription="Steps: 9, CFG 2")
        answer = ask()
        assert (values(answer)["steps"], values(answer)["cfg"]) == (5, 2.0)
        assert answer["settings"]["steps"]["origin"] == "override file"
        assert civitai.asked == []

    def test_a_sidecar_without_values_lends_its_hash(self, model, civitai):
        write_sidecar(model, civitai={"description": "A nice model"})
        assert values(ask())["steps"] == 8
        assert civitai.asked == [SIDECAR_SHA]
        assert recorded_hash(str(model)) == (SIDECAR_SHA, False)

    def test_a_stale_sidecar_does_not(self, model, civitai):
        write_sidecar(model, size=5_000_000)
        ask()
        assert civitai.asked == [SHA]

    def test_a_sampler_that_is_not_installed_counts_as_named(self, model, civitai):
        write_sidecar(model, modelDescription="sampler res_2s, scheduler: my_curve")
        answer = ask()
        assert answer["settings"]["scheduler"] == {
            "value": None,
            "origin": "sidecar, description: my_curve is not installed",
        }
        assert civitai.asked == []

    def test_a_named_sampler_beats_the_images_even_when_missing(
        self, comfy, model, civitai
    ):
        text = "Recommended sampler: res_2s, scheduler: simple"
        images = [{"meta": {"sampler": "Euler"}}]
        write_sidecar(model, modelDescription=text, civitai={"images": images})
        assert ask()["settings"]["sampler"] == {
            "value": None,
            "origin": "sidecar, description: res_2s is not installed",
        }
        write_override(comfy, samplers={"res_2s": "heun"})
        assert values(ask())["sampler"] == "heun"

    def test_a_named_sampler_in_an_online_answer(self, comfy, model, civitai):
        write_override(comfy, samplers={"res_2s": "heun"})
        civitai.answer = {
            "description": "Recommended sampler: res_2s",
            "images": [{"meta": {"sampler": "Euler"}}],
        }
        assert values(ask())["sampler"] == "heun"

    def test_junk_in_local_files_is_not_found(self, comfy, model, civitai):
        write_override(comfy, models={"a": {"steps": -3, "cfg": "x"}})
        write_sidecar(model, civitai={"images": [{"meta": {"steps": [1]}}, 3]})
        assert values(ask())["steps"] == 8
        write_sidecar(model, civitai=["x"])
        assert values(ask())["steps"] == 8


class TestOneNameInTwoFolders:
    @pytest.fixture
    def second(self, comfy, model, monkeypatch):
        """A checkpoint of the same relative name; the first file is `model`."""
        path = comfy.models / "checkpoints" / "Krea2" / "a.safetensors"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"other weights")
        paths = [str(model), str(path)]
        monkeypatch.setattr(service, "model_paths", lambda name: paths)
        monkeypatch.setattr(settings_node, "model_paths", lambda name: paths)
        monkeypatch.setattr(settings_node, "lora_manager_sidecar_root", lambda: None)
        return path

    def test_the_sidecar_of_the_second_file_is_not_used(self, second, civitai):
        write_sidecar(second, modelDescription="Steps: 30")
        assert values(ask())["steps"] == 8
        assert civitai.asked == [SHA]

    @pytest.mark.parametrize("names_second,steps", [(True, 8), (False, 30)])
    def test_a_central_sidecar(
        self, model, second, civitai, tmp_path, monkeypatch, names_second, steps
    ):
        """Not used when it names the second file; one that names a file that is
        gone may be about a model that was moved."""
        central = tmp_path / "central"
        central.mkdir()
        file_path = str(second if names_second else tmp_path / "gone.safetensors")
        data = {"file_path": file_path, "modelDescription": "Steps: 30"}
        (central / "a.metadata.json").write_text(json.dumps(data))
        for module in (service, settings_node):
            monkeypatch.setattr(
                module, "lora_manager_sidecar_root", lambda: str(central)
            )
        assert values(ask())["steps"] == steps
        widgets = {"steps": 1, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}
        found, _ = settings_node.recommended_settings(
            NAME, widgets, dict.fromkeys(widgets, True)
        )
        assert found["steps"] == 30  # the other nodes keep their search

    def test_the_saved_answer_of_the_second_file_is_not_used(self, second, civitai):
        record_hash(str(second), os.stat(second), SIDECAR_SHA, True)
        write_answer(SIDECAR_SHA, {"description": "Steps: 30"})
        widgets = {"steps": 1, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}
        found, _ = settings_node.recommended_settings(
            NAME, widgets, dict.fromkeys(widgets, True)
        )
        assert found["steps"] == 1
        assert values(ask())["steps"] == 8


class TestRecheck:
    def test_asks_again_with_a_computed_hash(self, model, civitai):
        write_sidecar(model, civitai={"images": [{"meta": {"steps": 12}}]})
        answer = ask(recheck=True)
        assert civitai.asked == [SHA]
        assert values(answer)["steps"] == 8
        ask(recheck=True)
        assert civitai.asked == [SHA, SHA]

    def test_the_sidecar_fills_what_civitai_does_not_name(self, comfy, model, civitai):
        write_override(comfy, models={"a": {"cfg": 3}})
        write_sidecar(model, modelDescription="Steps: 9, Euler, simple")
        civitai.answer = {"description": "Steps: 8, CFG 1"}
        found = values(ask(recheck=True))
        assert found == {
            "steps": 8,
            "cfg": 3.0,
            "sampler": "euler",
            "scheduler": "simple",
        }

    def test_a_failure_keeps_the_local_values(self, model, civitai):
        write_sidecar(model, modelDescription="Steps: 9")
        civitai.answer = CivitaiError("Civitai is limiting requests.")
        answer = ask(recheck=True)
        assert values(answer)["steps"] == 9
        assert answer["message"] == "Civitai is limiting requests."

    def test_a_failure_keeps_the_cached_values(self, model, civitai):
        ask()
        civitai.answer = CivitaiError("down")
        assert values(ask(recheck=True))["steps"] == 8


class TestNoValues:
    def test_not_on_civitai_is_remembered(self, model, civitai):
        civitai.answer = None
        answer = ask()
        assert set(values(answer).values()) == {None}
        assert answer["message"] == service.NOT_ON_CIVITAI
        assert ask()["message"] == service.NOT_ON_CIVITAI
        assert len(civitai.asked) == 1
        civitai.answer = ONLINE
        assert values(ask(recheck=True))["steps"] == 8
        assert len(civitai.asked) == 2

    def test_known_but_without_settings(self, model, civitai):
        civitai.answer = {"description": "A nice model"}
        assert ask()["message"] == service.NO_SETTINGS
        assert ask()["message"] == service.NO_SETTINGS
        assert len(civitai.asked) == 1

    def test_failures_are_not_cached(self, model, civitai):
        civitai.answer = CivitaiError("down")
        assert ask()["message"] == "down"
        civitai.answer = ONLINE
        assert values(ask())["steps"] == 8

    def test_an_empty_file_is_not_looked_up(self, model, civitai):
        model.write_bytes(b"")
        assert ask()["message"] == service.EMPTY_MODEL
        assert civitai.asked == []


class TestHashing:
    def test_progress_is_passed_on(self, model, civitai, monkeypatch):
        monkeypatch.setattr(service.hasher, "request", lambda path: Progress(3, 9))
        assert look_up(NAME) == {"status": "hashing", "done": 3, "total": 9}
        assert civitai.asked == []


class TestWhichModels:
    def test_a_full_path_in_a_model_folder(self, model, civitai):
        assert values(ask(str(model)))["steps"] == 8

    @pytest.mark.parametrize("name", ["b.safetensors", "a.txt", "", "a", "x\0.sft"])
    def test_others_are_not_found(self, model, civitai, name):
        with pytest.raises(ModelNotFoundError):
            look_up(name)

    def test_a_file_that_is_not_a_model_is_never_read(self, comfy, civitai):
        import folder_paths

        secret = comfy.models / "notes.txt"
        secret.write_text("x")
        folder_paths.get_full_path = lambda kind, name: str(secret)
        with pytest.raises(ModelNotFoundError):
            look_up("notes.txt")

    def test_overrides_match_the_name_that_was_asked_for(self, comfy, model, civitai):
        write_override(comfy, models={"Krea2/*": {"steps": 5}})
        assert values(ask())["steps"] == 5
        assert settings_node.model_paths(NAME) == [str(model)]
