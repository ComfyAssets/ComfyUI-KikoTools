"""The cached Civitai answers and the hashes that lead to them."""

import json
import os

import pytest

from kikotools.tools.model_settings import civitai_cache, model_hashes
from kikotools.tools.model_settings.civitai_cache import (
    cache_stamp,
    cached_civitai,
    read_answer,
    reduce_answer,
    write_answer,
)
from kikotools.tools.model_settings.model_hashes import record_hash, recorded_hash

SHA = "ab" * 32
OTHER = "cd" * 32
NTFS_STEP_NS = 1000  # NTFS keeps 100 ns steps, Python's utime rounds to them
ANSWER = {
    "id": 7,
    "description": "<p>Use <b>8 steps</b></p>",
    "files": [{"name": "secret.safetensors"}],
    "images": [
        {
            "url": "https://example.com/a.png",
            "meta": {"steps": 8, "cfgScale": 1, "sampler": "Euler a", "prompt": "x"},
        }
    ],
}


@pytest.fixture
def model(comfy, tmp_path):
    path = tmp_path / "m.safetensors"
    path.write_bytes(b"weights")
    return path


def record(path, sha=SHA, computed=True):
    record_hash(str(path), os.stat(path), sha, computed)


class TestReduceAnswer:
    def test_only_what_the_lookup_reads_is_kept(self):
        assert reduce_answer(ANSWER) == {
            "description": "Use 8 steps",
            "images": [{"meta": {"steps": 8, "cfgScale": 1.0, "sampler": "Euler a"}}],
        }

    def test_reducing_twice_changes_nothing(self):
        once = reduce_answer({**ANSWER, "model": {"description": "a &lt;b&gt; < c"}})
        assert reduce_answer(once) == once

    @pytest.mark.parametrize(
        "answer",
        [
            {},
            {"description": 5, "images": "x", "model": "y"},
            {"images": [None, 1, {"meta": None}, {"meta": [1]}, {"meta": {}}]},
            {"images": [{"meta": {"steps": "many", "cfgScale": [], "sampler": {}}}]},
            {"images": [{"meta": {"steps": 10**9, "sampler": "x" * 100}}]},
        ],
    )
    def test_odd_answers_hold_nothing(self, answer):
        assert reduce_answer(answer) == {"description": "", "images": []}

    def test_a_long_text_of_open_tags_is_quick(self):
        text = reduce_answer({"description": "<" * 5_000_000})["description"]
        assert text == ""


class TestAnswers:
    def test_an_answer_is_kept(self, comfy):
        assert read_answer(SHA) is None
        write_answer(SHA, ANSWER)
        assert read_answer(SHA).civitai == reduce_answer(ANSWER)
        stored = (comfy.user / f"kikotools/civitai_cache/{SHA}.json").read_text()
        assert "secret" not in stored and "example.com" not in stored

    def test_the_same_answer_leaves_the_file(self, comfy, monkeypatch):
        write_answer(SHA, ANSWER)
        monkeypatch.setattr(civitai_cache, "write_json", None)
        write_answer(SHA, ANSWER)

    def test_not_found_counts_for_a_day(self, comfy, monkeypatch):
        now = 1_000_000.0
        monkeypatch.setattr(civitai_cache.time, "time", lambda: now)
        write_answer(SHA, None)
        assert read_answer(SHA).civitai is None
        now += 24 * 3600 - 1
        assert read_answer(SHA) is not None
        now += 2
        assert read_answer(SHA) is None
        now = 5.0  # the clock was set back
        assert read_answer(SHA) is None

    @pytest.mark.parametrize(
        "text",
        [
            "{}",
            '{"version": 2, "found": true, "civitai": {}}',
            '{"version": 1, "found": true, "civitai": []}',
            '{"version": 1, "found": false, "checked": "x"}',
            '{"version": 1, "found": false, "checked": true}',
            '{"version": 1, "found": 1}',
        ],
    )
    def test_a_damaged_file_is_no_answer(self, comfy, text):
        folder = comfy.user / "kikotools" / "civitai_cache"
        folder.mkdir(parents=True)
        (folder / f"{SHA}.json").write_text(text)
        assert read_answer(SHA) is None

    @pytest.mark.parametrize("sha", ["", "../../x", "zz" * 32, SHA + "a", SHA + "\n"])
    def test_only_a_hash_names_a_file(self, comfy, sha, disk):
        assert read_answer(sha) is None
        write_answer(sha, ANSWER)
        assert not disk.about("civitai_cache")

    def test_without_comfy_there_is_no_cache(self, monkeypatch):
        monkeypatch.setattr(civitai_cache, "user_file", lambda *names: None)
        write_answer(SHA, ANSWER)
        assert read_answer(SHA) is None


class TestHashes:
    def test_kept_until_the_file_changes(self, model):
        assert recorded_hash(str(model)) is None
        record(model)
        assert recorded_hash(str(model)) == (SHA, True)
        stat = model.stat()
        os.utime(model, ns=(stat.st_atime_ns, stat.st_mtime_ns + NTFS_STEP_NS))
        assert recorded_hash(str(model)) is None

    def test_another_size_is_another_file(self, model):
        record(model)
        stat = model.stat()
        model.write_bytes(b"longer weights")
        os.utime(model, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert recorded_hash(str(model)) is None

    def test_a_link_and_its_target_share_a_hash(self, model):
        link = model.parent / "link.safetensors"
        try:
            link.symlink_to(model)
        except OSError:
            pytest.skip("links need a permission here")
        record(link)
        assert recorded_hash(str(model)) == (SHA, True)

    def test_damaged_entries_are_ignored(self, comfy, model):
        store = comfy.user / "kikotools" / "model_hashes.json"
        store.parent.mkdir()
        for files in ([], {os.path.realpath(model): 3}, {os.path.realpath(model): {}}):
            store.write_text(json.dumps({"files": files}))
            assert recorded_hash(str(model)) is None
        record(model, sha="no hash")
        assert recorded_hash(str(model)) is None

    def test_a_model_that_was_deleted(self, model):
        record(model)
        model.unlink()
        assert recorded_hash(str(model)) is None

    def test_a_missing_file_or_store(self, comfy, tmp_path, model, monkeypatch):
        assert recorded_hash(str(tmp_path / "gone")) is None
        monkeypatch.setattr(model_hashes, "user_file", lambda *names: None)
        record(model)
        assert recorded_hash(str(model)) is None


class TestStamp:
    def test_changes_with_a_new_answer_only(self, comfy, model, tmp_path):
        empty = cache_stamp()
        record(model)
        assert cache_stamp() == empty  # a hash alone brings no settings
        write_answer(SHA, None)
        assert cache_stamp() == empty
        write_answer(OTHER, ANSWER)
        assert cache_stamp() == empty  # no model leads to it
        write_answer(SHA, ANSWER)
        found = cache_stamp()
        assert found != empty
        write_answer(SHA, ANSWER)
        assert cache_stamp() == found
        write_answer(SHA, {"description": "9 steps"})
        assert cache_stamp() not in (empty, found)

    def test_for_some_models(self, comfy, model, tmp_path):
        other = tmp_path / "other.safetensors"
        other.write_bytes(b"x")
        before = cache_stamp([str(other)])
        record(model)
        write_answer(SHA, ANSWER)
        assert cache_stamp([str(other)]) == before
        assert cache_stamp([str(model)]) != cache_stamp([])

    def test_cached_civitai(self, comfy, model):
        assert cached_civitai([str(model)]) is None
        record(model)
        assert cached_civitai([str(model)]) is None
        write_answer(SHA, ANSWER)
        assert cached_civitai(["/gone", str(model)]) == reduce_answer(ANSWER)
