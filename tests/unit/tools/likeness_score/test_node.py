"""The KikoLikenessScore node's interface and how it wires the parts together."""

import sys

import pytest
import torch

from kikotools import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from kikotools.tools.likeness_score import KikoLikenessScoreNode, logic, node
from kikotools.tools.local_image_loader.logic import create_empty_tensor

from .frozen_strips import add_strips_before_labels


@pytest.fixture
def scored(monkeypatch):
    """Replace models and scoring; records what the node asked for."""
    calls = {}

    def score_images(reference, images, detector_path, adaface_path, best_match):
        calls["score"] = (len(reference), len(images), detector_path, adaface_path)
        calls["best_match"] = best_match
        return calls["scores"]

    def score_style(style_reference, images, dinov2_path):
        assert "score" in calls  # a reference without a face fails before this
        calls["style"] = (len(style_reference), len(images), dinov2_path)
        return calls["style_scores"]

    def ensure_model(model):
        assert "score" not in calls  # every file is there before the work starts
        calls.setdefault("models", []).append(model.name)
        return model.name

    monkeypatch.setattr(node, "require", calls.setdefault("packages", []).append)
    monkeypatch.setattr(node, "ensure_model", ensure_model)
    monkeypatch.setattr(node, "score_images", score_images)
    monkeypatch.setattr(node, "score_style", score_style)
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
    # A new widget goes last, so the values in saved workflows keep their places.
    assert list(inputs["optional"]) == [
        "labels",
        "style_reference",
        "face",
        "best_from",
        "show_labels",
    ]
    assert inputs["optional"]["style_reference"][0] == "IMAGE"
    assert inputs["optional"]["face"][0] == ["largest", "best match"]
    assert inputs["optional"]["face"][1]["default"] == "largest"
    assert inputs["optional"]["best_from"][0] == "INT"
    assert inputs["optional"]["best_from"][1]["default"] == 0
    assert inputs["optional"]["best_from"][1]["min"] == 0
    assert KikoLikenessScoreNode.RETURN_TYPES == (
        "IMAGE",
        "FLOAT",
        "STRING",
        "INT",
        "FLOAT",
    )
    assert KikoLikenessScoreNode.RETURN_NAMES == (
        "images",
        "scores",
        "report",
        "best_index",
        "style_scores",
    )
    assert KikoLikenessScoreNode.OUTPUT_IS_LIST == (False, True, False, False, True)
    assert len(KikoLikenessScoreNode.OUTPUT_TOOLTIPS) == 5


def test_only_the_style_scores_are_said_to_be_0_to_1():
    tooltips = dict(
        zip(KikoLikenessScoreNode.RETURN_NAMES, KikoLikenessScoreNode.OUTPUT_TOOLTIPS)
    )

    assert "0-1" in tooltips["style_scores"]
    assert "0-1" not in tooltips["scores"]
    assert "below 0" in tooltips["scores"]


def test_description_says_the_weights_are_non_commercial():
    assert "non-commercial" in KikoLikenessScoreNode.DESCRIPTION


def test_scores_a_batch(scored):
    scored["scores"] = [0.2, 0.6, -1.0]
    images = torch.rand(3, 64, 64, 3)

    out, scores, report, best, style = KikoLikenessScoreNode().score(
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
    assert style == [-1.0, -1.0, -1.0]


def test_without_a_style_reference_nothing_of_dinov2_is_touched(scored):
    scored["scores"] = [0.5]
    images = torch.rand(1, 64, 64, 3)

    KikoLikenessScoreNode().score(images, images, True)

    assert "style" not in scored
    assert scored["packages"] == ["cv2", "onnxruntime"]
    assert scored["models"] == [
        "det_10g.onnx",
        "adaface_vit_base_webface4m.safetensors",
    ]


def test_scores_the_style_too(scored):
    scored["scores"], scored["style_scores"] = [0.2, -1.0], [0.9758, 0.5]

    images = torch.rand(2, 64, 64, 3)

    out, scores, report, best, style = KikoLikenessScoreNode().score(
        torch.rand(1, 32, 32, 3),
        images,
        True,
        "a\nb",
        torch.rand(40, 16, 16, 3),
    )

    assert scored["style"] == (40, 2, "dinov2_base.safetensors")
    assert "transformers" in scored["packages"]
    assert scores == [0.2, -1.0]
    assert style == [0.9758, 0.5]
    assert torch.equal(out, logic.add_strips(images, scores, style, best=0))
    assert best == 0  # the style does not choose the best image
    assert "40 style pictures" in report
    assert "style  98%  a" in report


def test_a_batch_of_one_without_annotation_is_returned_unchanged(scored):
    scored["scores"] = [0.5]
    images = torch.rand(1, 64, 64, 3)

    out, scores, report, best, _ = KikoLikenessScoreNode().score(images, images, False)

    assert out is images
    assert scores == [0.5]
    assert "image 0" in report
    assert best == 0


@pytest.mark.parametrize(
    "choice, best_match",
    [({}, False), ({"face": "largest"}, False), ({"face": "best match"}, True)],
)
def test_the_face_choice_reaches_the_scores_and_the_report(scored, choice, best_match):
    scored["scores"] = [0.5]
    images = torch.rand(1, 64, 64, 3)

    _, _, report, _, _ = KikoLikenessScoreNode().score(images, images, True, **choice)

    assert scored["best_match"] is best_match
    assert ("best match" in report) is best_match


def test_an_unknown_face_choice_stops_before_any_model_is_fetched(scored):
    images = torch.rand(1, 8, 8, 3)

    with pytest.raises(ValueError, match="'smallest'.*'largest', 'best match'"):
        KikoLikenessScoreNode().score(images, images, True, face="smallest")

    assert "models" not in scored


def test_best_from_keeps_the_images_before_it_from_being_the_best(scored):
    scored["scores"] = [0.9, 0.4, 0.6]
    images = torch.rand(3, 64, 64, 3)

    _, scores, report, best, _ = KikoLikenessScoreNode().score(
        images, images, True, best_from=1
    )

    assert scores == [0.9, 0.4, 0.6]
    assert best == 2
    assert "image 2  (best)" in report
    assert "image 0  (left out of best)" in report


@pytest.mark.parametrize(
    "scores, best_from, best",
    [([0.9, 0.4, 0.6], 0, 0), ([0.9, 0.4, 0.6], 1, 2), ([0.9, -1.0, -1.0], 1, -1)],
)
def test_the_outline_goes_around_the_best_image(scored, scores, best_from, best):
    scored["scores"] = scores
    images = torch.rand(3, 64, 64, 3)

    out, _, _, index, _ = KikoLikenessScoreNode().score(
        images, images, True, best_from=best_from
    )

    plain = logic.add_strips(images, scores)
    changed = [i for i in range(3) if not torch.equal(out[i], plain[i])]
    assert index == best
    assert changed == ([] if best == -1 else [best])


@pytest.mark.parametrize("best_from", [2, 7, -1])
def test_best_from_outside_the_batch_stops_before_any_model_is_fetched(
    scored, best_from
):
    images = torch.rand(2, 8, 8, 3)

    with pytest.raises(ValueError, match=f"'best_from' is {best_from}.* 2 images"):
        KikoLikenessScoreNode().score(images, images, True, best_from=best_from)

    assert "models" not in scored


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


def three_batches():
    names = ("reference", "images", "style_reference")
    return {name: torch.rand(1, 8, 8, 3) for name in names}


@pytest.mark.parametrize("empty", ["reference", "images", "style_reference"])
def test_an_empty_batch_is_refused(scored, empty):
    batches = three_batches()
    batches[empty] = torch.rand(0, 8, 8, 3)

    with pytest.raises(ValueError, match=f"'{empty}' has no images"):
        KikoLikenessScoreNode().score(**batches, annotate=True)


@pytest.mark.parametrize("unpicked", ["reference", "style_reference"])
def test_a_loader_with_nothing_picked_is_refused(scored, unpicked):
    batches = three_batches()
    batches[unpicked] = create_empty_tensor()

    with pytest.raises(ValueError, match=f"'{unpicked}' .*Pick images"):
        KikoLikenessScoreNode().score(**batches, annotate=True)

    assert "score" not in scored


@pytest.mark.parametrize("package", ["cv2", "onnxruntime", "transformers"])
def test_a_missing_package_stops_before_any_download(monkeypatch, package):
    for name in ("cv2", "onnxruntime", "transformers"):
        monkeypatch.setitem(sys.modules, name, object())
    monkeypatch.setitem(sys.modules, package, None)
    monkeypatch.setattr(node, "ensure_model", lambda model: pytest.fail("downloaded"))
    images = torch.rand(1, 8, 8, 3)

    with pytest.raises(ImportError, match=package):
        KikoLikenessScoreNode().score(images, images, True, style_reference=images)


def test_importing_the_pack_needs_no_optional_package():
    # They are imported when the node runs, so the other nodes load without them.
    import subprocess
    from pathlib import Path

    code = (
        "import sys; sys.modules['cv2'] = sys.modules['onnxruntime'] = "
        "sys.modules['transformers'] = None; "
        "import kikotools; print('KikoLikenessScore' in kikotools.NODE_CLASS_MAPPINGS)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[4],
        capture_output=True,
        text=True,
    )
    assert done.stdout.strip().endswith("True"), done.stderr


def test_show_labels_is_the_last_input_and_off_by_default():
    optional = KikoLikenessScoreNode.INPUT_TYPES()["optional"]

    assert list(optional)[-1] == "show_labels"
    assert optional["show_labels"][0] == "BOOLEAN"
    assert optional["show_labels"][1]["default"] is False
    assert "annotate" in optional["show_labels"][1]["tooltip"]


@pytest.mark.parametrize("labels", [None, "photo\nepoch 1"])
def test_show_labels_forwards_the_given_or_fallback_names(scored, labels):
    scored["scores"] = [0.5, 0.2]
    images = torch.rand(2, 64, 64, 3)

    out, *_ = KikoLikenessScoreNode().score(
        images, images, True, labels, show_labels=True
    )

    names = logic.image_names(labels, 2)
    assert torch.equal(out, logic.add_strips(images, [0.5, 0.2], None, 0, names))


@pytest.mark.parametrize("channels", [3, 4])
@pytest.mark.parametrize("with_style", [False, True])
@pytest.mark.parametrize("scores, best", [([0.5, 0.2], 0), ([-1.0, -1.0], -1)])
def test_show_labels_off_leaves_the_tiles_as_they_were(
    scored, channels, with_style, scores, best
):
    scored["scores"] = scores
    scored["style_scores"] = [0.9, 0.3]
    images = torch.rand(2, 64, 96, channels)
    style_reference = images[:1] if with_style else None

    out, _, _, chosen, _ = KikoLikenessScoreNode().score(
        images, images, True, "a\nb", style_reference=style_reference
    )

    assert chosen == best
    style = [0.9, 0.3] if with_style else None
    assert torch.equal(out, add_strips_before_labels(images, scores, style, best))


def test_show_labels_without_annotate_changes_nothing(scored):
    scored["scores"] = [0.5]
    images = torch.rand(1, 64, 64, 3)

    out, *_ = KikoLikenessScoreNode().score(images, images, False, show_labels=True)

    assert out is images
