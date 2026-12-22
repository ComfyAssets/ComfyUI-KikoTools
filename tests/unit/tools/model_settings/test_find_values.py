"""Found and not found told apart, and what may count as a found value."""

import pytest

from kikotools.tools.model_settings import logic
from kikotools.tools.model_settings.logic import (
    FoundValue,
    find_values,
    from_description,
    sources_from_sidecar,
    locate_sidecar,
    number_in,
    usable,
)

SAMPLERS = ["euler", "er_sde"]
SCHEDULERS = ["simple", "karras"]


def find(*sources, substitutions=None):
    return find_values(list(sources), SAMPLERS, SCHEDULERS, substitutions or {})


class TestFindValues:
    def test_the_first_source_that_names_a_field_wins(self):
        found = find(("a", {"steps": 8}), ("b", {"steps": 9, "cfg": 0.0}))
        assert found["steps"] == FoundValue(8, "a")
        assert found["cfg"] == FoundValue(0.0, "b")

    def test_a_field_nobody_names_is_not_found(self):
        assert find(("a", {"steps": None}))["steps"] == FoundValue(None, "")

    def test_a_missing_sampler_is_named_but_has_no_value(self):
        found = find(("a", {"sampler": "res_2s"}))["sampler"]
        assert found == FoundValue(None, "a: res_2s is not installed")

    def test_a_missing_scheduler_is_substituted(self):
        found = find(
            ("a", {"scheduler": "bong_tangent"}),
            substitutions={"schedulers": {"bong_tangent": "karras"}},
        )["scheduler"]
        assert found.value == "karras"
        assert "substituted karras" in found.origin


class TestUsable:
    def test_values_a_ksampler_takes_are_kept(self):
        found = {"steps": 8, "cfg": 1, "sampler": "euler", "scheduler": "simple"}
        assert usable(found) == found
        assert isinstance(usable({"cfg": 1})["cfg"], float)

    @pytest.mark.parametrize(
        "found",
        [
            {"steps": 0},
            {"steps": 10001},
            {"steps": 8.5},
            {"steps": True},
            {"steps": 10**400},
            {"cfg": float("nan")},
            {"cfg": float("inf")},
            {"cfg": -1},
            {"cfg": 100.5},
            {"cfg": "much"},
            {"cfg": [1]},
            {"sampler": 3},
            {"sampler": ""},
            {"scheduler": "x" * 65},
            {"scheduler": None},
            {"denoise": 1},
        ],
    )
    def test_everything_else_is_dropped(self, found):
        assert usable(found) == {}

    def test_a_number_as_text_counts(self):
        assert number_in("7.5", 0, 100) == 7.5


class TestLocateSidecar:
    def test_next_to_the_model(self, tmp_path):
        model = tmp_path / "a.safetensors"
        sidecar = tmp_path / "a.metadata.json"
        sidecar.write_text('{"n": 1}')
        found = locate_sidecar([str(model)], None)
        assert found == ({"n": 1}, str(sidecar), str(model))

    def test_in_the_central_store(self, tmp_path):
        for folder, path in (("x", "/m/other/a.sft"), ("y", "/m/a.sft")):
            (tmp_path / folder).mkdir()
            (tmp_path / folder / "a.metadata.json").write_text(
                '{"file_path": "%s"}' % path
            )
        assert locate_sidecar(["/m/a.sft"], str(tmp_path)).model == "/m/a.sft"
        # Only the name is the same: its settings are a guess, its hash is not used.
        assert locate_sidecar(["/m/b/a.sft"], str(tmp_path)).model is None


class TestMissingSampler:
    def read(self, text, **kwargs):
        return from_description(text, SAMPLERS, SCHEDULERS, **kwargs)

    def test_kept_when_written_as_a_name_after_the_word(self):
        found = self.read("Sampler: res_2s/bong_tangent", keep_missing_sampler=True)
        assert found == {"sampler": "res_2s", "scheduler": "bong_tangent"}

    @pytest.mark.parametrize(
        "text", ["sampler: any will do", "the sampler my_thing", "sampler: (see x_y)"]
    )
    def test_prose_is_not_a_name(self, text):
        assert "sampler" not in self.read(text, keep_missing_sampler=True)

    @pytest.mark.parametrize("name", ["euler" + "_" * 80_000, "x_" + "y" * 63])
    def test_an_overlong_name_is_not_taken(self, name):
        assert self.read(f"sampler: {name}", keep_missing_sampler=True) == {}

    def test_the_longest_name_is_taken(self):
        name = "x_" + "y" * 62
        found = self.read(f"sampler: {name}", keep_missing_sampler=True)
        assert found == {"sampler": name}

    def test_an_installed_sampler_named_earlier_stays(self):
        text = "Euler works best. Sampler: res_2s is slower"
        assert self.read(text, keep_missing_sampler=True)["sampler"] == "euler"

    def test_nodes_that_read_a_sidecar_keep_their_results(self):
        sidecar = {
            "modelDescription": "Recommended sampler: res_2s",
            "civitai": {"images": [{"meta": {"sampler": "Euler"}}]},
        }
        sources = sources_from_sidecar(sidecar, SAMPLERS, SCHEDULERS)
        assert find(*sources)["sampler"].value == "euler"


class TestDescriptionText:
    def test_escaped_text_is_decoded_once(self, monkeypatch):
        seen = []
        real = logic.html.unescape
        monkeypatch.setattr(
            logic.html, "unescape", lambda text: seen.append(text) or real(text)
        )
        text = "<p>Recommended:&nbsp;8 steps &middot; CFG&nbsp;1 &middot; ER SDE</p>"
        sources = sources_from_sidecar({"modelDescription": text}, SAMPLERS, SCHEDULERS)
        assert sources[0] == (
            "description",
            {"steps": 8, "cfg": 1.0, "sampler": "er_sde"},
        )
        assert len(seen) == 1

    @pytest.mark.parametrize("bracket", ["<", "&lt;"])
    def test_a_long_run_of_open_brackets_is_quick(self, bracket):
        # Quadratic matching would take minutes here, not milliseconds.
        text = bracket * 300_000 + " Steps: 8"
        [_, (_, found)] = sources_from_sidecar(
            {"modelDescription": text}, SAMPLERS, SCHEDULERS
        )
        assert found == {"steps": 8}
