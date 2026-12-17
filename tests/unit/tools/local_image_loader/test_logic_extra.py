"""Extra coverage for Local Image Loader logic (scan)."""

import os
from unittest.mock import patch

import pytest

from kikotools.base.allowed_folders import AllowedFolder
from kikotools.tools.local_image_loader import logic
from kikotools.tools.local_image_loader.logic import scan_directory


@pytest.fixture
def files(tmp_path):
    (tmp_path / "cat.png").write_bytes(b"12345")
    (tmp_path / "dog.jpg").write_bytes(b"1")
    (tmp_path / "cat.mp4").write_bytes(b"1")
    (tmp_path / "cat.mp3").write_bytes(b"1")
    (tmp_path / "cat.txt").write_bytes(b"1")
    (tmp_path / ".hidden.png").write_bytes(b"1")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "cat2.png").write_bytes(b"1")
    (tmp_path / "catdir").mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "deep_cat.webp").write_bytes(b"1")
    return tmp_path


def test_load_image_bad_metadata_json_falls_back_to_raw(tmp_path):
    from PIL import Image, PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("prompt", "not json")
    info.add_text("workflow", "{bad")
    path = tmp_path / "m.png"
    Image.new("RGB", (2, 2)).save(path, pnginfo=info)
    _, meta = logic.load_image_from_path(str(path))
    assert meta["prompt"] == "not json"
    assert meta["workflow"] == "{bad"


class TestScanDirectory:
    def test_hide_dot_files_toggle(self, files):
        names = {i["name"] for i in scan_directory(str(files))}
        assert ".hidden.png" not in names
        names = {i["name"] for i in scan_directory(str(files), hide_dot_folders=False)}
        assert ".hidden.png" in names

    def test_sort_by_size_and_date(self, files):
        by_size = [
            i["name"]
            for i in scan_directory(str(files), sort_by="size", sort_order="desc")
            if i["type"] == "image"
        ]
        assert by_size[0] == "cat.png"
        by_date = scan_directory(str(files), sort_by="date")
        assert by_date[0]["type"] == "dir"

    def test_vanishing_file_skipped(self, files):
        real = os.stat

        def flaky(p, *a, **k):
            if str(p).endswith(".png"):
                raise FileNotFoundError
            return real(p, *a, **k)

        with patch.object(os, "stat", side_effect=flaky):
            names = {i["name"] for i in scan_directory(str(files))}
        assert "cat.png" not in names and "dog.jpg" in names

    def test_link_out_of_the_allowed_folders_is_left_out(self, tmp_path):
        inside, outside = tmp_path / "inside", tmp_path / "outside"
        for folder in (inside, outside):
            (folder / "set").mkdir(parents=True)
        (outside / "o.png").write_bytes(b"1")
        (inside / "a.png").write_bytes(b"1")
        (inside / "alias.png").symlink_to(inside / "a.png")
        (inside / "o.png").symlink_to(outside / "o.png")
        (inside / "out").symlink_to(outside)
        allowed = [AllowedFolder(str(inside), os.path.realpath(inside))]
        names = [i["name"] for i in scan_directory(str(inside), folders=allowed)]
        assert names == ["set", "a.png", "alias.png"]
        allowed.append(AllowedFolder(str(outside), os.path.realpath(outside)))
        names = [i["name"] for i in scan_directory(str(inside), folders=allowed)]
        assert names == ["out", "set", "a.png", "alias.png", "o.png"]
