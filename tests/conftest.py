"""
pytest configuration and fixtures for ComfyUI-KikoTools testing
Provides mock ComfyUI environments and test data
"""

import builtins
import os
import sys
import types
import pytest
import torch
from unittest.mock import MagicMock

# Mock folder_paths module before any imports that might use it
sys.modules["folder_paths"] = MagicMock()
sys.modules["folder_paths"].get_filename_list = MagicMock(return_value=[])
sys.modules["folder_paths"].get_folder_paths = MagicMock(return_value=["/mock/path"])
sys.modules["folder_paths"].base_path = "/mock/base"


@pytest.fixture
def mock_image_tensor():
    """
    Create a mock IMAGE tensor in ComfyUI format
    Shape: [batch, height, width, channels]
    """
    # Standard SDXL portrait format: 832x1216
    return torch.randn(1, 1216, 832, 3)


@pytest.fixture
def mock_image_tensor_square():
    """
    Create a mock square IMAGE tensor
    Shape: [batch, height, width, channels] - 1024x1024
    """
    return torch.randn(1, 1024, 1024, 3)


@pytest.fixture
def mock_latent_tensor():
    """
    Create a mock LATENT tensor in ComfyUI format
    ComfyUI latents are dictionaries with 'samples' key
    Latent dimensions are 1/8 of image dimensions
    Shape: [batch, channels, height/8, width/8]
    """
    # SDXL portrait latent: 104x152 (832/8 x 1216/8)
    samples = torch.randn(1, 4, 152, 104)
    return {"samples": samples}


@pytest.fixture
def mock_latent_tensor_square():
    """
    Create a mock square LATENT tensor
    Shape: [batch, channels, height/8, width/8] - 128x128 (1024/8)
    """
    samples = torch.randn(1, 4, 128, 128)
    return {"samples": samples}


@pytest.fixture
def sample_scale_factors():
    """
    Common scale factors for testing
    """
    return [1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0]


@pytest.fixture
def expected_sdxl_resolutions():
    """
    Expected SDXL-optimized resolutions for testing validation
    """
    return {
        # Square
        "1024x1024": (1024, 1024),
        # Portrait
        "896x1152": (896, 1152),
        "832x1216": (832, 1216),
        "768x1344": (768, 1344),
        "640x1536": (640, 1536),
        # Landscape
        "1152x896": (1152, 896),
        "1216x832": (1216, 832),
        "1344x768": (1344, 768),
        "1536x640": (1536, 640),
    }


@pytest.fixture
def mock_comfyui_node():
    """
    Mock ComfyUI node structure for testing
    """
    mock_node = MagicMock()
    mock_node.INPUT_TYPES = MagicMock(return_value={"required": {}, "optional": {}})
    mock_node.RETURN_TYPES = ("INT", "INT")
    mock_node.RETURN_NAMES = ("width", "height")
    mock_node.FUNCTION = "calculate_resolution"
    mock_node.CATEGORY = "ComfyAssets"
    return mock_node


def assert_divisible_by_8(width: int, height: int) -> None:
    """
    Helper function to assert dimensions are divisible by 8
    ComfyUI requirement for proper tensor operations
    """
    assert width % 8 == 0, f"Width {width} must be divisible by 8"
    assert height % 8 == 0, f"Height {height} must be divisible by 8"


def assert_reasonable_dimensions(
    width: int, height: int, min_size: int = 64, max_size: int = 8192
) -> None:
    """
    Helper function to assert dimensions are within reasonable bounds
    """
    assert (
        min_size <= width <= max_size
    ), f"Width {width} out of reasonable range [{min_size}, {max_size}]"
    assert (
        min_size <= height <= max_size
    ), f"Height {height} out of reasonable range [{min_size}, {max_size}]"


# Make helper functions available as pytest fixtures
@pytest.fixture
def assert_div_by_8():
    return assert_divisible_by_8


@pytest.fixture
def assert_reasonable_dims():
    return assert_reasonable_dimensions


class ComfyFolders:
    """A ComfyUI with its own input, output, temp, user and model folders."""

    def __init__(self, base):
        self.base = base
        for name in ("input", "output", "temp", "user", "models"):
            (base / name).mkdir(parents=True)
            setattr(self, name, base / name)
        self.settings = self.user / "kikotools" / "allowed_folders.txt"

    def module(self):
        fake = types.ModuleType("folder_paths")
        fake.base_path = str(self.base)
        fake.models_dir = str(self.models)
        fake.folder_names_and_paths = {
            kind: ([str(self.models / kind)], {".safetensors"})
            for kind in ("loras", "checkpoints", "diffusion_models")
        }
        for name in ("input", "output", "temp", "user"):
            setattr(fake, f"get_{name}_directory", lambda n=name: str(getattr(self, n)))
        fake.get_folder_paths = lambda kind: [str(self.models / kind)]
        fake.get_filename_list = lambda kind: []
        fake.get_full_path = lambda kind, name: None
        return fake

    def allow(self, *folders):
        """What the person who runs ComfyUI does: list the folders in the file."""
        self.settings.parent.mkdir(exist_ok=True)
        text = "".join(f"{folder}\n" for folder in folders)
        self.settings.write_text(text, encoding="utf-8")


@pytest.fixture
def comfy(tmp_path, monkeypatch):
    folders = ComfyFolders(tmp_path / "comfy")
    monkeypatch.setitem(sys.modules, "folder_paths", folders.module())
    return folders


class DiskSpy:
    """Every path handed to a filesystem function since the spy was installed."""

    def __init__(self):
        self.seen = []

    def about(self, text):
        return [path for path in self.seen if str(text) in path]

    def watch(self, monkeypatch, owner, name):
        real = getattr(owner, name)

        def watched(*args, **kwargs):
            if args and isinstance(args[0], (str, bytes, os.PathLike)):
                self.seen.append(os.fsdecode(args[0]))
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, watched)


@pytest.fixture
def disk(monkeypatch):
    """Records filesystem calls, to show that a refused path is never looked at."""
    spy = DiskSpy()
    for name in (
        "stat",
        "lstat",
        "listdir",
        "scandir",
        "readlink",
        "mkdir",
        "makedirs",
    ):
        spy.watch(monkeypatch, os, name)
    for name in ("realpath", "isdir", "isfile", "exists", "lexists", "islink"):
        spy.watch(monkeypatch, os.path, name)
    spy.watch(monkeypatch, os.path, "getmtime")
    spy.watch(monkeypatch, builtins, "open")
    return spy


class JsonPost:
    """A POST as ComfyUI's own page sends it."""

    scheme = "http"

    def __init__(self, body=None, content_type="application/json", headers=None):
        self.body = body
        self.content_type = content_type
        self.headers = {
            "Host": "127.0.0.1:8188",
            "Origin": "http://127.0.0.1:8188",
            **(headers or {}),
        }
        self.query = {}

    async def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


@pytest.fixture
def json_post():
    return JsonPost
