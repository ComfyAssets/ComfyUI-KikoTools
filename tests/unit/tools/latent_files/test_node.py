"""Tests for the Kiko latent save/load nodes."""

import os
import sys

import pytest
import torch

import kikotools
from kikotools.tools.latent_files import (
    KikoLoadLatestLatentNode,
    KikoSaveLatentToFolderNode,
)


@pytest.fixture
def out_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(
        sys.modules["folder_paths"],
        "get_output_directory",
        lambda: str(tmp_path),
        raising=False,
    )
    return tmp_path


def make_latent(value):
    return {"samples": torch.full((1, 4, 2, 2), float(value))}


class TestSaveNode:
    def test_saves_and_returns_input(self, out_dir):
        latent = make_latent(1)
        result = KikoSaveLatentToFolderNode().save(latent, "lat", "shot", "_a")
        assert result[0] is latent
        assert (out_dir / "lat" / "shot_a.safetensors").exists()

    def test_outside_folder_raises(self, out_dir):
        with pytest.raises(ValueError, match="output"):
            KikoSaveLatentToFolderNode().save(make_latent(1), "/tmp/elsewhere", "s", "")

    def test_metadata(self):
        assert getattr(KikoSaveLatentToFolderNode, "OUTPUT_NODE", False) is False
        assert KikoSaveLatentToFolderNode.RETURN_TYPES == ("LATENT",)
        assert KikoSaveLatentToFolderNode.CATEGORY == "🫶 ComfyAssets/📦 Latents"
        required = KikoSaveLatentToFolderNode.INPUT_TYPES()["required"]
        assert set(required) == {"latent", "folder", "filename", "suffix"}


class TestLoadNode:
    def test_loads_newest(self, out_dir):
        save = KikoSaveLatentToFolderNode()
        save.save(make_latent(1), "lat", "old", "")
        os.utime(out_dir / "lat" / "old.safetensors", ns=(10**9, 10**9))
        save.save(make_latent(2), "lat", "new", "")
        (latent,) = KikoLoadLatestLatentNode().load("lat", "date", False)
        assert torch.equal(latent["samples"], make_latent(2)["samples"])

    def test_ignores_non_latent_files(self, out_dir):
        KikoSaveLatentToFolderNode().save(make_latent(1), "lat", "ok", "")
        (out_dir / "lat" / "z.json").write_text("{}")
        (out_dir / "lat" / "zz.safetensors.tmp").write_bytes(b"half")
        (latent,) = KikoLoadLatestLatentNode().load("lat", "name", False)
        assert torch.equal(latent["samples"], make_latent(1)["samples"])

    def test_symlinked_file_outside_is_ignored(self, out_dir, tmp_path_factory):
        outside = tmp_path_factory.mktemp("outside")
        KikoSaveLatentToFolderNode().save(make_latent(9), "src", "x", "")
        os.replace(out_dir / "src" / "x.safetensors", outside / "x.safetensors")
        (out_dir / "lat").mkdir()
        os.symlink(outside / "x.safetensors", out_dir / "lat" / "latest.safetensors")
        with pytest.raises(FileNotFoundError):
            KikoLoadLatestLatentNode().load("lat", "date", False)

    def test_is_changed_tracks_new_save(self, out_dir):
        save = KikoSaveLatentToFolderNode()
        save.save(make_latent(1), "lat", "a", "")
        first = KikoLoadLatestLatentNode.IS_CHANGED("lat", "date", False)
        os.utime(out_dir / "lat" / "a.safetensors", ns=(10**9, 10**9))
        save.save(make_latent(2), "lat", "b", "")
        second = KikoLoadLatestLatentNode.IS_CHANGED("lat", "date", False)
        assert first != second

    def test_is_changed_error_string(self, out_dir):
        result = KikoLoadLatestLatentNode.IS_CHANGED("missing", "date", False)
        assert result.startswith("error: ")

    def test_metadata(self):
        required = KikoLoadLatestLatentNode.INPUT_TYPES()["required"]
        assert required["sort_by"][0] == ["date", "name"]
        assert required["sort_by"][1]["default"] == "date"
        assert required["oldest_first"][1]["default"] is False
        assert KikoLoadLatestLatentNode.CATEGORY == "🫶 ComfyAssets/📦 Latents"


def test_registered():
    assert kikotools.NODE_CLASS_MAPPINGS["KikoSaveLatentToFolder"] is (
        KikoSaveLatentToFolderNode
    )
    assert kikotools.NODE_CLASS_MAPPINGS["KikoLoadLatestLatent"] is (
        KikoLoadLatestLatentNode
    )
    assert (
        kikotools.NODE_DISPLAY_NAME_MAPPINGS["KikoSaveLatentToFolder"]
        == "Kiko Save Latent To Folder"
    )
    assert (
        kikotools.NODE_DISPLAY_NAME_MAPPINGS["KikoLoadLatestLatent"]
        == "Kiko Load Latest Latent"
    )


@pytest.mark.parametrize("filename", ["../../escaped", "a/b", "a\\b"])
def test_save_node_rejects_escaping_filename(out_dir, filename):
    with pytest.raises(ValueError, match="plain name"):
        KikoSaveLatentToFolderNode().save(make_latent(1), "lat", filename, "")
    assert [p for p in out_dir.rglob("*") if p.is_file()] == []
