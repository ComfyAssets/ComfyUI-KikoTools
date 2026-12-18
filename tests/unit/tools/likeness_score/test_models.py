"""The pinned model files: where they live, how they arrive, what is refused."""

import hashlib
import io
import sys
from types import SimpleNamespace

import pytest

from kikotools.tools.likeness_score import models
from kikotools.tools.model_downloader.base import ChecksumMismatchError
from kikotools.tools.model_downloader.huggingface import HuggingFaceDownloader

CONTENT = b"weights"
MODEL = models.ModelFile(
    name="face.onnx",
    repo="owner/repo",
    revision="abc123",
    path="models/face.onnx",
    sha256=hashlib.sha256(CONTENT).hexdigest(),
)


@pytest.fixture
def comfy_folders(monkeypatch, tmp_path):
    """folder_paths with a models directory and its real registration rules."""
    registry = {}

    def add(name, folder):
        paths, _ = registry.setdefault(name, ([], set()))
        if folder not in paths:
            paths.append(folder)

    module = SimpleNamespace(
        models_dir=str(tmp_path / "models"),
        folder_names_and_paths=registry,
        add_model_folder_path=add,
        get_folder_paths=lambda name: list(registry[name][0]),
    )
    monkeypatch.setitem(sys.modules, "folder_paths", module)
    monkeypatch.setattr(models, "_verified", set())
    return module


@pytest.fixture
def requests(monkeypatch):
    """Serve CONTENT for every download and record the URLs."""
    seen = SimpleNamespace(urls=[], content=CONTENT)

    class Response(io.BytesIO):
        def getheader(self, name):
            return str(len(seen.content))

    def open_url(self, request, follow_redirects=True):
        seen.urls.append(request.full_url)
        return Response(seen.content)

    monkeypatch.setattr(HuggingFaceDownloader, "open_url", open_url)
    return seen


def placed(folder, content=CONTENT):
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / MODEL.name
    file.write_bytes(content)
    return file


def test_the_files_are_pinned():
    assert models.DETECTOR.url == (
        "https://huggingface.co/public-data/insightface/resolve/"
        "33c1063c49c785b7652d3fd529f86fa4f149392b/models/buffalo_l/det_10g.onnx"
    )
    assert models.ADAFACE.url == (
        "https://huggingface.co/minchul/cvlface_adaface_vit_base_webface4m/resolve/"
        "c6fed2ff09ac0a29cccc72c09127ad7b4bd3fa9e/model.safetensors"
    )
    assert models.DINOV2.url == (
        "https://huggingface.co/facebook/dinov2-base/resolve/"
        "f9e44c814b77203eaa57a6bdbbd535f21ede1415/model.safetensors"
    )
    assert models.DINOV2.name == "dinov2_base.safetensors"
    assert models.DINOV2.sha256.startswith("d73036b5")
    assert models.DETECTOR.sha256.startswith("5838f7fe")
    assert models.ADAFACE.sha256.startswith("5fafd6b7")
    assert models.ADAFACE.name == "adaface_vit_base_webface4m.safetensors"


def test_a_missing_file_is_downloaded_once(comfy_folders, requests, tmp_path):
    path = models.ensure_model(MODEL)

    assert models.ensure_model(MODEL) == path
    assert requests.urls == [MODEL.url]
    expected = tmp_path / "models" / "face_identity" / "face.onnx"
    assert expected.samefile(path)
    assert expected.read_bytes() == CONTENT


def test_a_corrupt_download_is_discarded(comfy_folders, requests, tmp_path):
    requests.content = b"tampered"

    with pytest.raises(ChecksumMismatchError):
        models.ensure_model(MODEL)

    assert list((tmp_path / "models" / "face_identity").iterdir()) == []


def test_a_file_already_there_is_used(comfy_folders, requests, tmp_path):
    file = placed(tmp_path / "models" / "face_identity")

    assert models.ensure_model(MODEL) == str(file)
    assert requests.urls == []


def test_a_file_in_another_registered_folder_is_used(comfy_folders, requests, tmp_path):
    # extra_model_paths.yaml can register face_identity on another drive.
    file = placed(tmp_path / "other")
    comfy_folders.add_model_folder_path("face_identity", str(tmp_path / "other"))

    assert models.ensure_model(MODEL) == str(file)
    assert requests.urls == []


def test_a_download_goes_to_comfyuis_own_folder(comfy_folders, requests, tmp_path):
    # A folder registered by extra_model_paths.yaml comes first and may be read-only.
    comfy_folders.add_model_folder_path("face_identity", str(tmp_path / "other"))

    path = models.ensure_model(MODEL)

    assert (tmp_path / "models" / "face_identity" / MODEL.name).samefile(path)
    assert not (tmp_path / "other").exists()


def test_a_file_that_appears_before_the_download_is_not_trusted(
    comfy_folders, requests, monkeypatch, tmp_path
):
    # Another process can write it after the folders were searched. The downloader
    # then returns the existing file without hashing it.
    real = HuggingFaceDownloader.should_download

    def should_download(self, file_path, force=False):
        placed(tmp_path / "models" / "face_identity", b"something else")
        return real(self, file_path, force)

    monkeypatch.setattr(HuggingFaceDownloader, "should_download", should_download)

    for _ in range(2):
        with pytest.raises(ValueError, match="SHA-256"):
            models.ensure_model(MODEL)
    assert requests.urls == []


def test_a_wrong_file_already_there_is_refused_and_kept(
    comfy_folders, requests, tmp_path
):
    file = placed(tmp_path / "models" / "face_identity", b"something else")

    with pytest.raises(ValueError, match="SHA-256") as error:
        models.ensure_model(MODEL)

    assert f"face_identity/{MODEL.name} is not" in str(error.value)
    assert str(tmp_path) not in str(error.value)
    assert file.read_bytes() == b"something else"
    assert requests.urls == []


def test_an_unchanged_file_is_hashed_once_per_process(
    comfy_folders, monkeypatch, tmp_path
):
    file = placed(tmp_path / "models" / "face_identity")
    hashed = []
    real = models.sha256_of_file
    monkeypatch.setattr(
        models, "sha256_of_file", lambda path: hashed.append(path) or real(path)
    )

    models.ensure_model(MODEL)
    models.ensure_model(MODEL)
    assert len(hashed) == 1

    file.write_bytes(b"replaced while ComfyUI runs")
    with pytest.raises(ValueError, match="SHA-256"):
        models.ensure_model(MODEL)
