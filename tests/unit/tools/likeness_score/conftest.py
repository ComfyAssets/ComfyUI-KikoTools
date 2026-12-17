"""Keep these tests outside ComfyUI, whatever other test files left behind."""

import sys

import pytest


@pytest.fixture(autouse=True)
def no_comfy(monkeypatch):
    """Other tests stub parts of comfy for the whole session; hide those here."""
    for name in ("comfy", "comfy.model_management", "comfy.model_patcher"):
        monkeypatch.setitem(sys.modules, name, None)
