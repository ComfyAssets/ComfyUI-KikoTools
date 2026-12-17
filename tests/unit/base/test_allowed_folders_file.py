"""The settings file: created once, and old saved folders noted without allowing them."""

import os

import pytest

from kikotools.base import allowed_folders_file as file_mod
from kikotools.base.allowed_folders import allowed_folders, waiting_folder_count
from kikotools.base.allowed_folders_file import parse_lines, prepare_settings
from kikotools.tools.local_image_loader import node as node_mod


def test_created_with_an_explanation_that_allows_nothing(comfy):
    assert prepare_settings() == 0
    text = comfy.settings.read_text(encoding="utf-8")
    assert text == file_mod.TEMPLATE
    assert parse_lines(text) == []
    assert waiting_folder_count() == 0
    assert len(allowed_folders()) == 2


def test_an_existing_file_is_left_alone(comfy, tmp_path):
    comfy.allow(tmp_path)
    assert prepare_settings() == 0
    assert comfy.settings.read_text(encoding="utf-8") == f"{tmp_path}\n"


def test_old_folders_wait_until_someone_allows_or_deletes_them(comfy, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    assert prepare_settings([str(first), str(second), str(first)]) == 2
    assert prepare_settings([str(first)]) == 0  # already noted
    assert waiting_folder_count() == 2
    assert len(allowed_folders()) == 2

    text = comfy.settings.read_text(encoding="utf-8")
    text = text.replace(f"# {first}\n", f"{first}\n")
    comfy.settings.write_text(text, encoding="utf-8")
    assert waiting_folder_count() == 1
    assert [f.path for f in allowed_folders()[2:]] == [str(first)]

    text = text.replace(f"# {second}\n", "")
    comfy.settings.write_text(text, encoding="utf-8")
    assert waiting_folder_count() == 0


def test_old_folders_go_below_what_the_operator_wrote(comfy, tmp_path):
    comfy.allow()
    comfy.settings.write_text(str(tmp_path), encoding="utf-8")  # no line end
    assert prepare_settings(["D:\\Pictures", "\\\\nas\\pictures", "/srv/pictures"]) == 3
    lines = comfy.settings.read_text(encoding="utf-8").splitlines()
    assert lines[0] == str(tmp_path)
    assert parse_lines("\n".join(lines)) == [str(tmp_path)]


@pytest.mark.parametrize(
    "entry",
    ["/a\n/b", "/a\r/b", "/a\x0b/b", "/a\x0c/b", "/a\x85/b", "/a\u2028/b", "/a\x1c/b"]
    + ["/a\0", "/a\ud800", "relative", "", 5, None, "/" + "a" * 2000],
)
def test_an_old_value_cannot_add_a_line_of_its_own(comfy, entry):
    assert prepare_settings([entry]) == 0
    assert parse_lines(comfy.settings.read_text(encoding="utf-8")) == []


def test_without_a_user_folder_nothing_happens(monkeypatch, comfy):
    monkeypatch.setattr(file_mod, "settings_path", lambda: None)
    assert prepare_settings(["/a"]) == 0
    assert not comfy.settings.exists()


class TestFirstStartAfterAnUpdate:
    """config.json of 1.12.0 is there, the settings file is not."""

    @pytest.fixture
    def old(self, comfy, tmp_path, monkeypatch):
        monkeypatch.setattr(node_mod, "CONFIG_FILE", str(tmp_path / "config.json"))
        folder = tmp_path / "pictures"
        folder.mkdir()
        node_mod.save_config({"saved_paths": [str(folder)], "last_path": str(folder)})
        return folder

    def test_saved_folders_are_noted_once(self, comfy, old):
        node_mod.prepare_allowed_folders()
        assert len(allowed_folders()) == 2
        assert waiting_folder_count() == 1

        # Deleted by the operator: it stays away at the next start.
        comfy.settings.write_text("", encoding="utf-8")
        node_mod.prepare_allowed_folders()
        assert comfy.settings.read_text(encoding="utf-8") == ""
        assert node_mod.load_config()["last_path"] == str(old)

    def test_a_failed_write_is_tried_again_at_the_next_start(
        self, comfy, old, monkeypatch
    ):
        def full(*args, **kwargs):
            raise OSError("disk full")

        with monkeypatch.context() as patched:
            patched.setattr(os, "makedirs", full)
            node_mod.prepare_allowed_folders()
        node_mod.prepare_allowed_folders()
        assert waiting_folder_count() == 1

    @pytest.mark.parametrize("config", ["[]", '{"saved_paths": "oops"}', "{", '"x"'])
    def test_a_broken_config_still_gets_a_settings_file(
        self, comfy, tmp_path, monkeypatch, config
    ):
        monkeypatch.setattr(node_mod, "CONFIG_FILE", str(tmp_path / "broken.json"))
        (tmp_path / "broken.json").write_text(config)
        node_mod.prepare_allowed_folders()
        assert comfy.settings.read_text(encoding="utf-8") == file_mod.TEMPLATE
