"""Hashes: from a sidecar that still describes the file, else computed once."""

import hashlib
import os
import threading
import time

import pytest

from kikotools.tools.model_hint import hashing
from kikotools.tools.model_hint.hashing import (
    HashFailedError,
    ModelHasher,
    Progress,
    sidecar_hash,
)
from kikotools.tools.model_settings.logic import Sidecar
from kikotools.tools.model_settings.model_hashes import recorded_hash

SHA = "ab" * 32
STEP_NS = 1000  # NTFS keeps steps of 100 ns
PATIENCE = 10  # seconds; only a broken test waits that long


@pytest.fixture
def model(comfy, tmp_path):
    path = tmp_path / "m.safetensors"
    path.write_bytes(b"weights" * 1000)
    return path


def expected(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def finish(hasher, path):
    until = time.monotonic() + PATIENCE
    while time.monotonic() < until:
        answer = hasher.request(str(path))
        if isinstance(answer, str):
            return answer
    raise AssertionError("the hash was never finished")


class TestSidecarHash:
    @pytest.fixture
    def sidecar(self, model):
        path = model.with_name("m.metadata.json")
        path.write_text("{}")
        stat = model.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        data = {"sha256": SHA.upper(), "size": stat.st_size}
        return Sidecar(data, str(path), str(model))

    def test_used_while_it_describes_the_file(self, model, sidecar):
        assert sidecar_hash(sidecar, str(model)) == SHA

    @pytest.mark.parametrize("extra", [-1024, 1023.9])
    def test_civitai_sizes_are_rounded(self, model, sidecar, extra):
        sidecar.data["size"] += extra
        assert sidecar_hash(sidecar, str(model)) == SHA

    @pytest.mark.parametrize(
        "change",
        [
            {"size": 1},
            {"size": None},
            {"size": "big"},
            {"sha256": ""},
            {"sha256": None},
            {"sha256": "ab"},
            {"sha256": hashing.EMPTY_FILE},
        ],
    )
    def test_not_used_otherwise(self, model, sidecar, change):
        changed = sidecar._replace(data={**sidecar.data, **change})
        assert sidecar_hash(changed, str(model)) is None

    def test_not_used_when_the_model_is_newer(self, model, sidecar):
        stat = model.stat()
        os.utime(model, ns=(stat.st_atime_ns, stat.st_mtime_ns + STEP_NS))
        assert sidecar_hash(sidecar, str(model)) is None

    def test_not_used_for_another_file(self, model, sidecar):
        assert sidecar_hash(None, str(model)) is None
        assert sidecar_hash(sidecar._replace(model=None), str(model)) is None
        assert sidecar_hash(sidecar._replace(model="/other"), str(model)) is None
        assert sidecar_hash(sidecar._replace(path="/gone"), str(model)) is None


class TestModelHasher:
    def test_computed_and_kept(self, model):
        assert finish(ModelHasher(), model) == expected(model)
        assert recorded_hash(str(model)) == (expected(model), True)

    def test_an_empty_file(self, model):
        model.write_bytes(b"")
        assert finish(ModelHasher(), model) == hashing.EMPTY_FILE

    def test_progress_and_one_file_at_a_time(self, model, monkeypatch):
        other = model.with_name("other.safetensors")
        other.write_bytes(b"other")
        gate, active, seen = threading.Event(), [], []
        real = hashing.hash_file

        def held(path, on_progress):
            active.append(path)
            seen.append(len(active))
            on_progress(7)
            assert gate.wait(PATIENCE)
            try:
                return real(path, on_progress)
            finally:
                active.pop()

        monkeypatch.setattr(hashing, "hash_file", held)
        monkeypatch.setattr(hashing, "SHORT_WAIT", 0.05)
        hasher = ModelHasher()
        assert hasher.request(str(model)) == Progress(7, model.stat().st_size)
        assert hasher.request(str(other)) == Progress(0, 5)
        assert hasher.request(str(model)).done == 7  # asked again, not started again
        gate.set()
        assert finish(hasher, other) == expected(other)
        assert finish(hasher, model) == expected(model)
        assert seen == [1, 1]

    def test_a_file_that_changes_meanwhile(self, model, monkeypatch):
        real = hashing.hash_file

        def changed(path, on_progress):
            result = real(path, on_progress)
            model.write_bytes(b"new")
            return result

        monkeypatch.setattr(hashing, "hash_file", changed)
        hasher = ModelHasher()
        with pytest.raises(HashFailedError, match="changed"):
            finish(hasher, model)
        assert recorded_hash(str(model)) is None
        monkeypatch.setattr(hashing, "hash_file", real)
        assert finish(hasher, model) == expected(model)

    def test_a_file_that_cannot_be_read(self, model, monkeypatch):
        def broken(path, on_progress):
            raise PermissionError(13, "no", path)

        monkeypatch.setattr(hashing, "hash_file", broken)
        with pytest.raises(HashFailedError) as caught:
            finish(ModelHasher(), model)
        assert str(model.parent) not in str(caught.value)

    def test_a_file_that_is_gone(self, tmp_path):
        with pytest.raises(HashFailedError):
            ModelHasher().request(str(tmp_path / "gone.safetensors"))
