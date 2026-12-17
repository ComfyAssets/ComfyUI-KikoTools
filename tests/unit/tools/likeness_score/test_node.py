"""The KikoLikenessScore node's interface and how it wires the parts together."""

import sys

import pytest
import torch

from kikotools import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from kikotools.tools.likeness_score import KikoLikenessScoreNode, node
from kikotools.tools.local_image_loader.logic import create_empty_tensor


@pytest.fixture
def scored(monkeypatch):
    """Replace models and scoring; records what the node asked for."""
    calls = {}

    def score_images(reference, images, detector_path, adaface_path):
        calls["score"] = (len(reference), len(images), detector_path, adaface_path)
        return calls["scores"]

    monkeypatch.setattr(node, "require", lambda module: None)
    monkeypatch.setattr(node, "ensure_model", lambda model: model.name)
    monkeypatch.setattr(node, "score_images", score_images)
    return calls


def test_registered_with_the_image_nodes():
    assert NODE_CLASS_MAPPINGS["KikoLikenessScore"] is KikoLikenessScoreNode
    assert NODE_DISPLAY_NAME_MAPPINGS["KikoLikenessScore"] == "Kiko Likeness Score"
    assert (
        KikoLikenessScoreNode.CATEGORY == NODE_CLASS_MAPPINGS["KikoSaveImage"].CATEGORY
    )


def test_inputs_and_outputs():
    inputs = KikoLikenessScoreNode.INPUT_TYPES()

    assert inputs["required"]["reference"][0] == "IMAGE"
    assert inputs["required"]["images"][0] == "IMAGE"
    assert inputs["required"]["annotate"][0] == "BOOLEAN"
    assert inputs["required"]["annotate"][1]["default"] is True
    assert inputs["optional"]["labels"][0] == "STRING"
    assert KikoLikenessScoreNode.RETURN_TYPES == ("IMAGE", "FLOAT", "STRING", "INT")
    assert KikoLikenessScoreNode.RETURN_NAMES == (
        "images",
        "scores",
        "report",
        "best_index",
    )
    assert KikoLikenessScoreNode.OUTPUT_IS_LIST == (False, True, False, False)


def test_description_says_the_weights_are_non_commercial():
    assert "non-commercial" in KikoLikenessScoreNode.DESCRIPTION


def test_scores_a_batch(scored):
    scored["scores"] = [0.2, 0.6, -1.0]
    images = torch.rand(3, 64, 64, 3)

    out, scores, report, best = KikoLikenessScoreNode().score(
        torch.rand(2, 32, 32, 3), images, True, "a\nb\nc"
    )

    assert scored["score"] == (
        2,
        3,
        "det_10g.onnx",
        "adaface_vit_base_webface4m.safetensors",
    )
    assert out.shape[0] == 3 and out.shape[1] > 64
    assert scores == [0.2, 0.6, -1.0]
    assert "1.  60%  match       b" in report
    assert "2 reference photos" in report
    assert best == 1


def test_a_batch_of_one_without_annotation_is_returned_unchanged(scored):
    scored["scores"] = [0.5]
    images = torch.rand(1, 64, 64, 3)

    out, scores, report, best = KikoLikenessScoreNode().score(images, images, False)

    assert out is images
    assert scores == [0.5]
    assert "image 0" in report
    assert best == 0


def test_no_face_anywhere(scored):
    scored["scores"] = [-1.0]

    result = KikoLikenessScoreNode().score(
        torch.rand(1, 8, 8, 3), torch.rand(1, 64, 64, 3), True
    )

    assert result[1] == [-1.0]
    assert result[3] == -1


def test_a_wrong_label_count_stops_before_any_model_is_fetched(scored):
    images = torch.rand(2, 8, 8, 3)

    with pytest.raises(ValueError, match="1 label.* 2 images"):
        KikoLikenessScoreNode().score(images, images, True, "only one")

    assert "score" not in scored


@pytest.mark.parametrize("empty", ["reference", "images"])
def test_an_empty_batch_is_refused(scored, empty):
    batches = {"reference": torch.rand(1, 8, 8, 3), "images": torch.rand(1, 8, 8, 3)}
    batches[empty] = torch.rand(0, 8, 8, 3)

    with pytest.raises(ValueError, match=f"'{empty}' has no images"):
        KikoLikenessScoreNode().score(**batches, annotate=True)


def test_a_loader_with_nothing_picked_is_refused(scored):
    nothing_picked = create_empty_tensor()

    with pytest.raises(ValueError, match="'reference' .*[Pp]ick images"):
        KikoLikenessScoreNode().score(nothing_picked, torch.rand(1, 8, 8, 3), True)

    assert "score" not in scored


@pytest.mark.parametrize("package", ["cv2", "onnxruntime"])
def test_a_missing_package_stops_before_any_download(monkeypatch, package):
    for name in ("cv2", "onnxruntime"):
        monkeypatch.setitem(sys.modules, name, object())
    monkeypatch.setitem(sys.modules, package, None)
    monkeypatch.setattr(node, "ensure_model", lambda model: pytest.fail("downloaded"))
    images = torch.rand(1, 8, 8, 3)

    with pytest.raises(ImportError, match=package):
        KikoLikenessScoreNode().score(images, images, True)


def test_importing_the_pack_needs_neither_optional_package():
    # They are imported when the node runs, so the other nodes load without them.
    import subprocess
    from pathlib import Path

    code = (
        "import sys; sys.modules['cv2'] = sys.modules['onnxruntime'] = None; "
        "import kikotools; print('KikoLikenessScore' in kikotools.NODE_CLASS_MAPPINGS)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[4],
        capture_output=True,
        text=True,
    )
    assert done.stdout.strip().endswith("True"), done.stderr
