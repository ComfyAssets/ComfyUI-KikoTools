"""Tests for latent file save/load logic."""

import os
import re
import stat

import pytest
import safetensors.torch
import torch
from safetensors.torch import save_file

from kikotools.tools.latent_files.logic import (
    latent_filename,
    latent_files,
    load_latent,
    resolve_folder,
    save_latent,
)


class TestResolveFolder:
    def test_relative_joins_output(self, tmp_path):
        out = tmp_path / "out"
        out.mkdir()
        got = resolve_folder("latents/x", str(out))
        assert got == os.path.realpath(out / "latents" / "x")

    def test_absolute_inside_passes(self, tmp_path):
        target = tmp_path / "sub"
        assert resolve_folder(str(target), str(tmp_path)) == os.path.realpath(target)

    def test_output_dir_itself_passes(self, tmp_path):
        assert resolve_folder(str(tmp_path), str(tmp_path)) == os.path.realpath(
            tmp_path
        )

    def test_absolute_outside_raises_naming_folder(self, tmp_path):
        with pytest.raises(ValueError, match="/tmp/elsewhere") as exc:
            resolve_folder("/tmp/elsewhere", str(tmp_path))
        assert "output" in str(exc.value)

    @pytest.mark.parametrize("folder", ["../x", "a/../../x"])
    def test_traversal_raises(self, tmp_path, folder):
        out = tmp_path / "out"
        out.mkdir()
        with pytest.raises(ValueError, match="output"):
            resolve_folder(folder, str(out))

    def test_sibling_with_prefix_name_raises(self, tmp_path):
        out = tmp_path / "out"
        out.mkdir()
        sibling = tmp_path / "out2"
        sibling.mkdir()
        with pytest.raises(ValueError, match="output"):
            resolve_folder(str(sibling / "x"), str(out))

    @pytest.mark.parametrize("folder", ["", "  "])
    def test_empty_raises(self, tmp_path, folder):
        with pytest.raises(ValueError, match="Latent folder is empty"):
            resolve_folder(folder, str(tmp_path))

    def test_symlinked_output_dir_accepts_both_spellings(self, tmp_path):
        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / "link"
        os.symlink(real, link)
        via_link = resolve_folder(str(link / "a"), str(link))
        via_real = resolve_folder(str(real / "a"), str(link))
        assert via_link == via_real == os.path.realpath(real / "a")

    def test_symlink_inside_pointing_outside_raises(self, tmp_path):
        out = tmp_path / "out"
        out.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        os.symlink(outside, out / "escape")
        with pytest.raises(ValueError, match="escape"):
            resolve_folder("escape", str(out))
        with pytest.raises(ValueError, match="output"):
            resolve_folder(str(out / "escape" / "deeper"), str(out))


class TestLatentFilename:
    def test_combines_parts(self):
        assert latent_filename(" shot ", " _a ") == "shot_a.safetensors"

    def test_empty_uses_random(self):
        assert re.match(r"^latent_[0-9a-f]{16}\.safetensors$", latent_filename("", ""))


class TestSaveLoad:
    def test_round_trip_with_extras(self, tmp_path):
        samples = torch.randn(2, 4, 8, 8).transpose(2, 3)
        assert not samples.is_contiguous()
        mask = torch.ones(2, 1, 8, 8)
        path = save_latent(
            {"samples": samples, "noise_mask": mask, "batch_index": [3, 5]},
            str(tmp_path),
            "a.safetensors",
        )
        assert path == str(tmp_path / "a.safetensors")
        loaded = load_latent(path)
        assert torch.equal(loaded["samples"], samples)
        assert torch.equal(loaded["noise_mask"], mask)
        assert loaded["batch_index"] == [3, 5]
        assert isinstance(loaded["batch_index"], list)
        assert all(isinstance(i, int) for i in loaded["batch_index"])

    def test_samples_only(self, tmp_path):
        path = save_latent(
            {"samples": torch.zeros(1, 4, 2, 2)}, str(tmp_path), "b.safetensors"
        )
        assert set(load_latent(path)) == {"samples"}

    def test_no_tmp_left_and_overwrite(self, tmp_path):
        save_latent(
            {"samples": torch.zeros(1, 4, 2, 2)}, str(tmp_path), "c.safetensors"
        )
        path = save_latent(
            {"samples": torch.ones(1, 4, 2, 2)}, str(tmp_path), "c.safetensors"
        )
        assert sorted(os.listdir(tmp_path)) == ["c.safetensors"]
        assert torch.equal(load_latent(path)["samples"], torch.ones(1, 4, 2, 2))

    def test_creates_folder(self, tmp_path):
        target = tmp_path / "new" / "deep"
        save_latent({"samples": torch.zeros(1, 4, 2, 2)}, str(target), "d.safetensors")
        assert (target / "d.safetensors").exists()

    def test_missing_samples_raises(self, tmp_path):
        with pytest.raises(ValueError, match="samples"):
            save_latent({}, str(tmp_path), "e.safetensors")

    def test_crt_format_loads(self, tmp_path):
        t = torch.randn(1, 4, 2, 2)
        p = str(tmp_path / "crt.safetensors")
        save_file({"latent": t}, p)
        loaded = load_latent(p)
        assert set(loaded) == {"samples"}
        assert torch.equal(loaded["samples"], t)

    def test_load_without_latent_key_raises(self, tmp_path):
        p = str(tmp_path / "bad.safetensors")
        save_file({"other": torch.zeros(1)}, p)
        with pytest.raises(ValueError, match="bad.safetensors"):
            load_latent(p)


class TestLatentFiles:
    @pytest.fixture
    def folder(self, tmp_path):
        for name, mtime in (("f2", 200), ("f10", 300), ("f1", 100)):
            p = tmp_path / f"{name}.safetensors"
            p.write_bytes(b"x")
            os.utime(p, ns=(mtime * 10**9, mtime * 10**9))
        (tmp_path / "notes.json").write_text("{}")
        (tmp_path / "x.safetensors.tmp").write_bytes(b"x")
        (tmp_path / "sub.safetensors").mkdir()
        return tmp_path

    def names(self, paths):
        return [os.path.basename(p) for p in paths]

    def test_date_newest_first(self, folder):
        got = latent_files(str(folder), "date", False)
        assert self.names(got) == [
            "f10.safetensors",
            "f2.safetensors",
            "f1.safetensors",
        ]
        assert os.path.isabs(got[0])

    def test_date_oldest_first(self, folder):
        got = latent_files(str(folder), "date", True)
        assert self.names(got) == [
            "f1.safetensors",
            "f2.safetensors",
            "f10.safetensors",
        ]

    def test_date_ties_use_natural_name(self, tmp_path):
        for name in ("t10", "t2"):
            p = tmp_path / f"{name}.safetensors"
            p.write_bytes(b"x")
            os.utime(p, ns=(5 * 10**9, 5 * 10**9))
        got = latent_files(str(tmp_path), "date", False)
        assert self.names(got) == ["t2.safetensors", "t10.safetensors"]

    def test_name_order(self, folder):
        assert self.names(latent_files(str(folder), "name", False)) == [
            "f1.safetensors",
            "f2.safetensors",
            "f10.safetensors",
        ]
        assert self.names(latent_files(str(folder), "name", True)) == [
            "f10.safetensors",
            "f2.safetensors",
            "f1.safetensors",
        ]

    def test_missing_folder(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            latent_files(str(tmp_path / "nope"), "date", False)

    def test_empty_folder(self, tmp_path):
        with pytest.raises(FileNotFoundError, match=re.escape(str(tmp_path))):
            latent_files(str(tmp_path), "date", False)

    def test_bad_sort(self, folder):
        with pytest.raises(ValueError, match="alphabetical"):
            latent_files(str(folder), "alphabetical", False)


class TestNameContainment:
    @pytest.mark.parametrize(
        "filename,suffix",
        [
            ("../../escaped", ""),
            ("a/b", ""),
            ("/tmp/abs", ""),
            ("shot", "/../x"),
            ("a\\b", ""),
            ("shot", "..\\x"),
            ("..", ""),
        ],
    )
    def test_latent_filename_rejects_path_parts(self, filename, suffix):
        with pytest.raises(ValueError, match="plain name"):
            latent_filename(filename, suffix)

    def test_dotted_plain_name_allowed(self):
        assert latent_filename("shot..v2", "") == "shot..v2.safetensors"

    def test_save_latent_rejects_escaping_name_and_writes_nothing(self, tmp_path):
        folder = tmp_path / "out" / "lat"
        for name in ("../../escaped.safetensors", "sub/x.safetensors"):
            with pytest.raises(ValueError, match="must stay inside"):
                save_latent({"samples": torch.zeros(1, 4, 2, 2)}, str(folder), name)
        absolute = str(tmp_path / "abs.safetensors")
        with pytest.raises(ValueError, match="must stay inside"):
            save_latent({"samples": torch.zeros(1, 4, 2, 2)}, str(folder), absolute)
        assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == []


class TestHardening:
    def test_symlinked_latent_file_is_ignored(self, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        save_file({"latent": torch.zeros(1)}, str(outside / "x.safetensors"))
        folder = tmp_path / "out" / "lat"
        folder.mkdir(parents=True)
        os.symlink(outside / "x.safetensors", folder / "latest.safetensors")
        with pytest.raises(FileNotFoundError):
            latent_files(str(folder), "date", False)

    def test_symlink_skipped_but_regular_file_kept(self, tmp_path):
        outside = tmp_path / "x.safetensors"
        save_file({"latent": torch.zeros(1)}, str(outside))
        folder = tmp_path / "lat"
        folder.mkdir()
        os.symlink(outside, folder / "link.safetensors")
        save_file({"latent": torch.zeros(1)}, str(folder / "real.safetensors"))
        assert latent_files(str(folder), "name", False) == [
            str(folder / "real.safetensors")
        ]

    def test_planted_symlinks_are_not_followed(self, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        sentinel = outside / "latent.safetensors"
        sentinel.write_bytes(b"keep me")
        folder = tmp_path / "lat"
        folder.mkdir()
        os.symlink(sentinel, folder / "shot.safetensors.tmp")
        os.symlink(outside, folder / ".kiko-x")
        path = save_latent(
            {"samples": torch.ones(1, 4, 2, 2)}, str(folder), "shot.safetensors"
        )
        assert sentinel.read_bytes() == b"keep me"
        assert os.listdir(outside) == ["latent.safetensors"]
        assert torch.equal(load_latent(path)["samples"], torch.ones(1, 4, 2, 2))

    def test_failed_write_leaves_no_temp_and_reraises(self, tmp_path, monkeypatch):
        def boom(_tensors, filename):
            with open(filename, "wb") as handle:
                handle.write(b"half")
            raise RuntimeError("disk on fire")

        monkeypatch.setattr(safetensors.torch, "save_file", boom)
        with pytest.raises(RuntimeError, match="disk on fire"):
            save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")
        assert os.listdir(tmp_path) == []

    def test_successful_save_leaves_only_the_latent(self, tmp_path):
        save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")
        assert os.listdir(tmp_path) == ["a.safetensors"]

    def test_save_streams_to_a_temp_dir_inside_folder(self, tmp_path, monkeypatch):
        def no_bytes(*_a, **_k):
            raise AssertionError("whole file serialised in memory")

        seen = []
        real_save_file = safetensors.torch.save_file

        def spy(tensors, filename):
            parent = os.path.dirname(filename)
            seen.append((filename, os.stat(parent).st_mode & 0o777))
            real_save_file(tensors, filename)

        monkeypatch.setattr(safetensors.torch, "save", no_bytes)
        monkeypatch.setattr(safetensors.torch, "save_file", spy)
        save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")

        assert len(seen) == 1
        filename, dir_mode = seen[0]
        temp_dir = os.path.dirname(filename)
        assert os.path.dirname(temp_dir) == str(tmp_path)
        assert os.path.basename(temp_dir).startswith(".kiko-")
        assert dir_mode == 0o700

    @pytest.mark.parametrize("mask", [0o022, 0o027])
    @pytest.mark.parametrize("existing", [False, True])
    def test_saved_file_mode_follows_umask(self, tmp_path, mask, existing):
        target = tmp_path / "a.safetensors"
        if existing:
            target.write_bytes(b"old")
            target.chmod(0o600)
        previous = os.umask(mask)
        try:
            save_latent({"samples": torch.ones(1)}, str(tmp_path), target.name)
            after = os.umask(mask)
        finally:
            os.umask(previous)
        assert stat.S_IMODE(target.stat().st_mode) == 0o666 & ~mask
        assert after == mask

    def test_saved_file_mode_comes_from_a_probe_file(self, tmp_path, monkeypatch):
        probes = []
        real_open = os.open

        def narrowed_open(path, flags, mode=0o777, **kwargs):
            parent = os.path.basename(os.path.dirname(str(path)))
            if parent.startswith(".kiko-") and flags & os.O_EXCL:
                probes.append(mode)
                mode = 0o604
            return real_open(path, flags, mode, **kwargs)

        previous = os.umask(0o022)
        try:
            monkeypatch.setattr(os, "open", narrowed_open)
            save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")
        finally:
            os.umask(previous)
        assert probes == [0o666]
        assert stat.S_IMODE((tmp_path / "a.safetensors").stat().st_mode) == 0o604
        assert os.listdir(tmp_path) == ["a.safetensors"]

    def test_save_never_touches_the_process_umask(self, tmp_path, monkeypatch):
        def forbidden(_mask):
            raise AssertionError("os.umask is process-wide")

        real_umask = os.umask
        previous = real_umask(0o027)
        try:
            monkeypatch.setattr(os, "umask", forbidden)
            save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")
        finally:
            real_umask(previous)
        assert stat.S_IMODE((tmp_path / "a.safetensors").stat().st_mode) == 0o640

    def test_probe_close_error_leaves_nothing_and_reraises(self, tmp_path, monkeypatch):
        real_open, real_close = os.open, os.close
        probe_fds = set()

        def tracked_open(path, *args, **kwargs):
            fd = real_open(path, *args, **kwargs)
            if os.path.basename(str(path)) == "mode-probe":
                probe_fds.add(fd)
            return fd

        def failing_close(fd):
            real_close(fd)
            if fd in probe_fds:
                probe_fds.discard(fd)
                raise OSError("probe close failed")

        monkeypatch.setattr(os, "open", tracked_open)
        monkeypatch.setattr(os, "close", failing_close)
        with pytest.raises(OSError, match="probe close failed"):
            save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")
        assert os.listdir(tmp_path) == []

    def test_long_filename_saves(self, tmp_path):
        name = latent_filename("n" * 236, "")
        path = save_latent({"samples": torch.ones(1)}, str(tmp_path), name)
        assert os.listdir(tmp_path) == [name]
        assert torch.equal(load_latent(path)["samples"], torch.ones(1))

    def test_loader_ignores_leftover_temp_dir(self, tmp_path):
        leftover = tmp_path / ".kiko-dead"
        leftover.mkdir()
        save_file({"latent": torch.zeros(1)}, str(leftover / "latent.safetensors"))
        with pytest.raises(FileNotFoundError):
            latent_files(str(tmp_path), "date", False)
        save_file({"latent": torch.zeros(1)}, str(tmp_path / "real.safetensors"))
        assert latent_files(str(tmp_path), "date", False) == [
            str(tmp_path / "real.safetensors")
        ]

    def test_failed_replace_cleans_temp_and_reraises(self, tmp_path, monkeypatch):
        def bad_replace(*_a):
            raise OSError("no replace")

        monkeypatch.setattr(os, "replace", bad_replace)
        with pytest.raises(OSError, match="no replace"):
            save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")
        assert os.listdir(tmp_path) == []

    def test_temp_file_is_never_directly_in_folder(self, tmp_path, monkeypatch):
        seen = []
        real_replace = os.replace
        monkeypatch.setattr(
            os, "replace", lambda s, d: (seen.append(s), real_replace(s, d))
        )
        save_latent({"samples": torch.ones(1)}, str(tmp_path), "a.safetensors")
        assert seen and os.path.dirname(seen[0]) != str(tmp_path)

    def test_corrupt_file_names_path(self, tmp_path):
        bad = tmp_path / "bad.safetensors"
        bad.write_bytes(b"garbage")
        with pytest.raises(ValueError, match="Cannot read latent file") as exc:
            load_latent(str(bad))
        assert str(bad) in str(exc.value)
        assert exc.value.__cause__ is not None
