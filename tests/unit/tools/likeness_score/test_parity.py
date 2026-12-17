"""Scores and crops must match Fizgig's, on real photos that never enter the repo.

Skipped unless KIKOTOOLS_LIKENESS_PARITY names a local JSON file:

    {"detector": ".../det_10g.onnx", "adaface": ".../adaface....safetensors",
     "references": [{"path": "a.png", "crop": "a.npy"}, ...],
     "samples": [{"path": "b.png", "crop": "b.npy", "score": 0.61}, ...]}

Crops are 112x112x3 RGB uint8 arrays from InsightFace's norm_crop. A sample in which
Fizgig finds no face has null for both its score and its crop.

The file can hold a style set as well, or instead:

    {"style": {"dinov2": ".../model.safetensors",
               "references": [{"path": "a.png"}, ...],
               "samples": [{"path": "b.png", "style": 0.97}, ...]}}

The references must have one size, as in an IMAGE batch. Run it with ComfyUI's own
Python, whose OpenCV, onnxruntime and transformers are the ones the node uses.
"""

import json
import os
from pathlib import Path

import numpy as np
import pytest
import torch
from PIL import Image

from kikotools.tools.likeness_score import logic, style

VARIABLE = "KIKOTOOLS_LIKENESS_PARITY"
MAX_SCORE_DIFFERENCE = 0.01
MAX_CROP_DIFFERENCE = 2.0  # mean absolute difference, out of 255

pytestmark = pytest.mark.skipif(
    not os.environ.get(VARIABLE), reason=f"{VARIABLE} is not set"
)


@pytest.fixture(scope="module")
def parity_file():
    path = Path(os.environ[VARIABLE])
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def recorded(parity_file):
    if "references" not in parity_file:
        pytest.skip("The file has no likeness set")
    return parity_file


@pytest.fixture(scope="module")
def recorded_style(parity_file):
    if "style" not in parity_file:
        pytest.skip("The file has no style set")
    return parity_file["style"]


def load(entry):
    """A picture as ComfyUI's Load Image gives it."""
    with Image.open(entry["path"]) as image:
        pixels = np.array(image.convert("RGB")).astype(np.float32) / 255.0
    return torch.from_numpy(pixels)


def test_crops_match_insightface(recorded):
    entries = recorded["references"] + recorded["samples"]
    detector = logic.FaceDetector(logic.open_session(recorded["detector"]))

    crops = logic.face_crops(map(load, entries), detector)

    differences = []
    for number, (entry, crop) in enumerate(zip(entries, crops)):
        assert (crop is None) == (entry["crop"] is None), f"entry {number}"
        if crop is not None:
            expected = np.load(entry["crop"]).astype(np.float64)
            differences.append(float(np.abs(crop - expected).mean()))
    print("crop differences:", [round(d, 4) for d in differences])
    assert max(differences) <= MAX_CROP_DIFFERENCE


def test_scores_match_fizgig(recorded):
    references = [load(entry) for entry in recorded["references"]]
    samples = recorded["samples"]

    scores = logic.score_images(
        references,
        [load(entry) for entry in samples],
        recorded["detector"],
        recorded["adaface"],
    )

    expected = [logic.NO_FACE if s["score"] is None else s["score"] for s in samples]
    for number, (want, got) in enumerate(zip(expected, scores), start=1):
        print(f"sample {number}: Fizgig {want:.5f}, node {got:.5f}, {got - want:+.5f}")
    assert [s == logic.NO_FACE for s in scores] == [
        s == logic.NO_FACE for s in expected
    ]
    assert scores == pytest.approx(expected, abs=MAX_SCORE_DIFFERENCE, rel=0)


def test_style_scores_match_fizgig(recorded_style):
    samples = recorded_style["samples"]
    batch = torch.stack([load(entry) for entry in recorded_style["references"]])

    scores = style.score_style(
        batch, [load(entry) for entry in samples], recorded_style["dinov2"]
    )

    expected = [sample["style"] for sample in samples]
    for number, (want, got) in enumerate(zip(expected, scores), start=1):
        print(f"sample {number}: Fizgig {want:.4f}, node {got:.4f}, {got - want:+.4f}")
    assert scores == pytest.approx(expected, abs=MAX_SCORE_DIFFERENCE, rel=0)
