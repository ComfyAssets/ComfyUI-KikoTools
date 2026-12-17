"""The one decision: which paths a request or a workflow may read."""

import logging
import os
import sys

import pytest

from kikotools.base import allowed_folders as folders_mod
from kikotools.base.allowed_folders import (
    allowed_folders,
    is_remote_drive,
    resolve_allowed,
    waiting_folder_count,
)


@pytest.fixture(autouse=True)
def forget_warnings():
    folders_mod._warned.clear()


@pytest.fixture
def outside(tmp_path):
    folder = tmp_path / "outside"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.png").write_bytes(b"x")
    return folder


def listed():
    return [folder.path for folder in allowed_folders()[2:]]


class TestWhichFolders:
    def test_input_and_output_are_always_allowed(self, comfy):
        assert [f.path for f in allowed_folders()] == [
            str(comfy.input),
            str(comfy.output),
        ]
        assert resolve_allowed(str(comfy.temp)) is None
        assert resolve_allowed(str(comfy.user)) is None

    def test_a_listed_folder_counts_right_away_and_until_removed(self, comfy, outside):
        assert resolve_allowed(str(outside)) is None
        comfy.allow(outside)
        assert resolve_allowed(str(outside / "a.png")) == os.path.realpath(
            outside / "a.png"
        )
        comfy.allow()
        assert resolve_allowed(str(outside / "a.png")) is None

    def test_comments_quotes_and_blank_lines(self, comfy, outside):
        comfy.allow("# /never", "", f'  "{outside}"  ', f"#{outside / 'sub'}")
        assert listed() == [str(outside)]

    def test_byte_order_mark_from_notepad(self, comfy, outside):
        comfy.allow()
        comfy.settings.write_text(f"{outside}\n", encoding="utf-8-sig")
        assert listed() == [str(outside)]

    def test_a_file_that_is_not_utf8_allows_nothing(self, comfy, outside, caplog):
        comfy.allow()
        comfy.settings.write_bytes(f"{outside}\n".encode("utf-16"))
        assert listed() == []
        assert "UTF-8" in caplog.text

    def test_a_bad_line_is_skipped_and_said_once(self, comfy, outside, caplog):
        (outside / "file.txt").write_text("x")
        bad = [
            "relative/folder",
            "~/pictures",
            "//host/share",
            r"\\host\share",
            r"\\?\C:\x",
            str(outside / "missing"),
            str(outside / "file.txt"),
            os.path.abspath(os.sep),
        ]
        comfy.allow(*bad, outside)
        with caplog.at_level(logging.WARNING):
            assert listed() == [str(outside)]
            assert listed() == [str(outside)]
        assert len(caplog.records) == len(bad)

    def test_a_folder_that_appears_later_works_without_an_edit(self, comfy, tmp_path):
        drive = tmp_path / "drive"
        comfy.allow(drive)
        assert listed() == []
        drive.mkdir()
        assert listed() == [str(drive)]

    def test_home_and_the_folders_above_it_are_refused(
        self, comfy, tmp_path, monkeypatch
    ):
        home = tmp_path / "people" / "me"
        (home / "pictures").mkdir(parents=True)
        (tmp_path / "link").symlink_to(home)
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        comfy.allow(home, home.parent, tmp_path / "link", home / "pictures")
        assert listed() == [str(home / "pictures")]

    def test_a_mapped_network_drive_is_refused_before_it_is_looked_at(
        self, comfy, outside, monkeypatch, disk
    ):
        comfy.allow(outside)
        monkeypatch.setattr(
            folders_mod, "is_remote_drive", lambda path: path == str(outside)
        )
        assert listed() == []
        assert disk.about(outside) == []

    def test_a_folder_that_leads_to_a_network_share_is_refused(
        self, comfy, outside, monkeypatch
    ):
        comfy.allow(outside)
        real = os.path.realpath
        monkeypatch.setattr(
            os.path,
            "realpath",
            lambda p, **k: r"\\nas\x" if str(p) == str(outside) else real(p, **k),
        )
        assert listed() == []

    @pytest.mark.skipif(os.name == "nt", reason="asks Windows")
    def test_no_mapped_drives_elsewhere(self):
        assert is_remote_drive("Z:\\x") is False

    @pytest.mark.parametrize("kind", ["input", "output", "temp"])
    def test_settings_where_requests_can_save_are_not_used(
        self, comfy, outside, monkeypatch, kind
    ):
        user = getattr(comfy, kind) / "user"
        monkeypatch.setattr(comfy, "user", user)
        comfy.settings = user / "kikotools" / "allowed_folders.txt"
        comfy.settings.parent.mkdir(parents=True)
        comfy.allow(outside)
        assert listed() == []
        assert waiting_folder_count() == 0

    def test_without_comfyui(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "folder_paths", None)
        assert allowed_folders() == ()
        assert resolve_allowed(os.path.abspath(__file__)) is None


class TestDecision:
    def test_refused_by_its_text_without_touching_the_disk(
        self, comfy, outside, tmp_path, disk
    ):
        comfy.allow(comfy.input)
        for path in (
            str(outside / "a.png"),
            str(comfy.input / ".." / ".." / "outside" / "a.png"),
            f"{comfy.input}_probe",
            str(tmp_path / "probe"),
            "//probe/share/a.png",
            r"\\probe\share\a.png",
            "probe.png",
        ):
            disk.seen.clear()
            assert resolve_allowed(path) is None, path
            assert disk.about("outside") == [], path
            assert disk.about("probe") == [], path

    @pytest.mark.parametrize("bad", [None, "", 5, b"x", ["/a"], "/a\0b"])
    def test_not_a_path(self, comfy, bad):
        assert resolve_allowed(bad) is None

    def test_a_link_out_is_refused_until_its_target_is_allowed(self, comfy, outside):
        (comfy.input / "out").symlink_to(outside)
        (comfy.input / "a.png").symlink_to(outside / "a.png")
        assert resolve_allowed(str(comfy.input / "out" / "a.png")) is None
        assert resolve_allowed(str(comfy.input / "a.png")) is None
        comfy.allow(outside)
        assert resolve_allowed(str(comfy.input / "a.png")) == os.path.realpath(
            outside / "a.png"
        )

    def test_a_listed_link_works_in_both_spellings(self, comfy, outside, tmp_path):
        link = tmp_path / "datasets"
        link.symlink_to(outside)
        comfy.allow(link)
        real = os.path.realpath(outside / "a.png")
        assert resolve_allowed(str(link / "a.png")) == real
        assert resolve_allowed(real) == real

    def test_a_sibling_with_the_same_start_is_outside(self, comfy, tmp_path):
        for name in ("data", "data2"):
            (tmp_path / name).mkdir()
        comfy.allow(f"{tmp_path / 'data'}{os.sep}")
        assert resolve_allowed(str(tmp_path / "data")) is not None
        assert resolve_allowed(str(tmp_path / "data2")) is None
