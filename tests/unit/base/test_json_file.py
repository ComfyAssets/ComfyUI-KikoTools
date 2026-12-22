"""JSON files that are replaced whole or not at all."""

import os
import sys
import types

import pytest

from kikotools.base import json_file
from kikotools.base.json_file import read_json, user_file, write_json


def test_round_trip_makes_the_folder(tmp_path):
    path = str(tmp_path / "new" / "a.json")
    assert write_json(path, {"a": "é"})
    assert read_json(path) == {"a": "é"}
    assert os.listdir(tmp_path / "new") == ["a.json"]


@pytest.mark.parametrize("text", [b"[1]", b"{", b"\xff\xfe\x00", b"[" * 100_000])
def test_anything_but_an_object_is_nothing(tmp_path, text):
    path = tmp_path / "a.json"
    path.write_bytes(text)
    assert read_json(str(path)) is None
    assert read_json(str(tmp_path / "missing.json")) is None


def test_a_failed_write_keeps_the_old_file(tmp_path, monkeypatch, caplog):
    path = str(tmp_path / "a.json")
    write_json(path, {"a": 1})

    def refuse(*args):
        raise PermissionError("in use")

    monkeypatch.setattr(json_file.os, "replace", refuse)
    assert not write_json(path, {"a": 2})
    assert read_json(path) == {"a": 1}
    assert os.listdir(tmp_path) == ["a.json"]
    assert "a.json" in caplog.text


def test_user_file(comfy, monkeypatch):
    assert user_file("x.json") == str(comfy.user / "kikotools" / "x.json")
    monkeypatch.setitem(sys.modules, "folder_paths", None)
    assert user_file("x.json") is None


def test_a_folder_that_cannot_be_made(tmp_path):
    (tmp_path / "file").write_text("x")
    assert not write_json(str(tmp_path / "file" / "a.json"), {})


def test_a_temporary_file_that_cannot_be_removed(tmp_path, monkeypatch):
    def refuse(*args):
        raise PermissionError("in use")

    monkeypatch.setattr(json_file.os, "replace", refuse)
    monkeypatch.setattr(json_file.os, "remove", refuse)
    assert not write_json(str(tmp_path / "a.json"), {})


def test_a_host_without_a_user_folder(monkeypatch):
    monkeypatch.setitem(sys.modules, "folder_paths", types.ModuleType("folder_paths"))
    assert user_file("x.json") is None
    sys.modules["folder_paths"].get_user_directory = lambda: ""
    assert user_file("x.json") is None
