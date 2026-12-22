"""The lookup route: what it accepts, and what its answers give away."""

import asyncio
import json

import pytest

from kikotools import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from kikotools.tools.model_hint import routes
from kikotools.tools.model_hint.hashing import HashFailedError
from tests.conftest import JsonPost
from tests.unit.test_request_confinement import (  # noqa: F401
    SHARES,
    private,
    spellings,
)


def post(body, **kwargs):
    response = asyncio.run(routes.lookup_route(JsonPost(body, **kwargs)))
    return response.status, json.loads(response.text)


@pytest.fixture
def lookups(monkeypatch):
    calls = []

    def look_up(model, recheck):
        calls.append((model, recheck))
        return {"status": "done"}

    monkeypatch.setattr(routes, "look_up", look_up)
    return calls


def test_a_lookup_runs_off_the_event_loop(monkeypatch):
    def look_up(model, recheck):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        return {"status": "done", "model": model, "recheck": recheck}

    monkeypatch.setattr(routes, "look_up", look_up)
    answer = {"status": "done", "model": "a.sft", "recheck": True}
    assert post({"model": "a.sft", "recheck": True}) == (200, answer)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"model": 3},
        {"model": ""},
        {"model": "x" * 5000},
        {"model": "a", "recheck": "yes"},
    ],
)
def test_a_malformed_body(lookups, body):
    assert post(body)[0] == 400
    assert lookups == []


def test_other_pages_cannot_post(lookups):
    assert post({"model": "a"}, headers={"Origin": "http://evil.example"})[0] == 403
    assert post({"model": "a"}, content_type="text/plain")[0] == 415
    assert lookups == []


def test_paths_outside_the_model_folders(comfy, private, disk):  # noqa: F811
    answers = set()
    for path in spellings(private, "m.safetensors", comfy.models):
        disk.seen.clear()
        status, answer = post({"model": path})
        assert status == 404, path
        answers.add(json.dumps(answer))
        assert disk.about("unlisted") == [], path
    assert len(answers) == 1


def test_failures_do_not_name_folders(monkeypatch, caplog):
    def look_up(model, recheck):
        raise error

    monkeypatch.setattr(routes, "look_up", look_up)
    error = HashFailedError("The model file changed while it was read.")
    status, answer = post({"model": "a.sft"})
    assert (status, answer) == (409, {"error": str(error)})
    error = PermissionError(13, "denied", "/home/someone/models/a.sft")
    status, answer = post({"model": "a.sft"})
    assert status == 500 and "someone" not in answer["error"]
    assert "someone" in caplog.text


def test_the_node_does_nothing_when_a_workflow_runs():
    node = NODE_CLASS_MAPPINGS["KikoModelHint"]
    assert NODE_DISPLAY_NAME_MAPPINGS["KikoModelHint"] == "Kiko Model Hint"
    assert node.INPUT_TYPES() == {"required": {}}
    assert node.RETURN_TYPES == ()
    assert not getattr(node, "OUTPUT_NODE", False)
    assert node.CATEGORY == NODE_CLASS_MAPPINGS["KikoModelSettings"].CATEGORY
    assert getattr(node(), node.FUNCTION)() == ()
