"""The model files: pinned, checked by SHA-256, downloaded on first use.

They are never bundled. The two face models' weights are for non-commercial research
use; DINOv2-base is Apache-2.0.
"""

import os
from typing import List, NamedTuple, Set, Tuple

from ..model_downloader.base import sha256_of_file
from ..model_downloader.huggingface import HuggingFaceDownloader

FOLDER_NAME = "face_identity"


class ModelFile(NamedTuple):
    """A file in a Hugging Face repository at a fixed revision."""

    name: str  # the name it is saved under
    repo: str
    revision: str
    path: str  # inside the repository
    sha256: str

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{self.path}"


DETECTOR = ModelFile(
    name="det_10g.onnx",
    repo="public-data/insightface",
    # pragma: allowlist nextline secret
    revision="33c1063c49c785b7652d3fd529f86fa4f149392b",
    path="models/buffalo_l/det_10g.onnx",
    # pragma: allowlist nextline secret
    sha256="5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
)
ADAFACE = ModelFile(
    name="adaface_vit_base_webface4m.safetensors",
    repo="minchul/cvlface_adaface_vit_base_webface4m",
    # pragma: allowlist nextline secret
    revision="c6fed2ff09ac0a29cccc72c09127ad7b4bd3fa9e",
    path="model.safetensors",
    # pragma: allowlist nextline secret
    sha256="5fafd6b7d599a3ede5fac5bd1d01ad05e9e93e89b39b7687d4a3bc93ff2aebc0",
)
DINOV2 = ModelFile(
    name="dinov2_base.safetensors",
    repo="facebook/dinov2-base",
    # pragma: allowlist nextline secret
    revision="f9e44c814b77203eaa57a6bdbbd535f21ede1415",
    path="model.safetensors",
    # pragma: allowlist nextline secret
    sha256="d73036b56966966d07975d696bde331762f37297e2f095de8cea0040c3aa0841",
)

# (path, size, modification time) of every file whose hash was right.
_verified: Set[Tuple[str, int, int]] = set()


def model_folders() -> Tuple[str, List[str]]:
    """Register models/face_identity; return it and every folder under that name."""
    import folder_paths

    own = os.path.join(folder_paths.models_dir, FOLDER_NAME)
    folder_paths.add_model_folder_path(FOLDER_NAME, own)
    return own, list(folder_paths.get_folder_paths(FOLDER_NAME))


def ensure_model(model: ModelFile) -> str:
    """Path of the verified file, downloading it when no folder has it."""
    own_folder, folders = model_folders()
    for folder in folders:
        path = os.path.join(folder, model.name)
        if os.path.isfile(path):
            _verify(path, model)
            return path
    downloader = HuggingFaceDownloader()
    downloader.expected_sha256 = model.sha256
    # Not the first folder: one from extra_model_paths.yaml can be read-only.
    downloader.download(model.url, own_folder, filename=model.name)
    path = os.path.join(own_folder, model.name)
    if downloader.verified_path:
        _verified.add(_signature(path))
    else:  # it appeared in the meantime, so the downloader did not hash it
        _verify(path, model)
    return path


def _signature(path: str) -> Tuple[str, int, int]:
    stat = os.stat(path)
    return path, stat.st_size, stat.st_mtime_ns


def _verify(path: str, model: ModelFile) -> None:
    """Hash a file that was already there, once per process while it is unchanged."""
    signature = _signature(path)
    if signature in _verified:
        return
    actual = sha256_of_file(path)
    if actual != model.sha256:
        raise ValueError(
            f"{FOLDER_NAME}/{model.name} is not the expected file: its SHA-256 is {actual}, not "
            f"{model.sha256}. Delete it to download the right one."
        )
    _verified.add(signature)
