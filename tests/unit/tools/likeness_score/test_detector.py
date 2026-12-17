"""SCRFD pre- and post-processing, against a fake onnxruntime session."""

import sys
from types import SimpleNamespace

import numpy as np
import pytest

from kikotools.tools.likeness_score.detector import (
    Face,
    FaceDetector,
    find_faces,
    largest_face,
    non_max_suppression,
    open_session,
)

from .fakes import FakeSession, at_size, bright_square

pytest.importorskip("cv2")


def blank(height=640, width=640):
    return np.zeros((height, width, 3), dtype=np.uint8)


def test_session_runs_on_the_cpu_without_shape_warnings(monkeypatch):
    # The model file declares 640x640 output shapes, so onnxruntime warns about every
    # output of the 128x128 pass. Only errors are worth the user's console.
    made = {}
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            SessionOptions=SimpleNamespace,
            InferenceSession=lambda path, **kwargs: made.update(path=path, **kwargs),
        ),
    )

    open_session("det.onnx")

    assert made["path"] == "det.onnx"
    assert made["providers"] == ["CPUExecutionProvider"]
    assert made["sess_options"].log_severity_level == 3


def test_runs_the_small_and_the_large_input_size():
    session = FakeSession(bright_square)

    FaceDetector(session).detect(blank())

    assert [b.shape for b in session.blobs] == [(1, 3, 128, 128), (1, 3, 640, 640)]
    assert all(b.dtype == np.float32 for b in session.blobs)


def test_blob_is_rgb_and_scaled_like_insightface():
    session = FakeSession(bright_square)
    image = blank()
    image[:] = (0, 128, 255)  # BGR

    FaceDetector(session).detect(image)

    expected = [(value - 127.5) / 128.0 for value in (255, 128, 0)]
    np.testing.assert_allclose(session.blobs[1][0, :, 0, 0], expected)


@pytest.mark.parametrize(
    "height, width, filled",
    [(1000, 334, (640, 213)), (334, 1000, (213, 640)), (50, 50, (640, 640))],
)
def test_resize_truncates_and_pastes_top_left(height, width, filled):
    session = FakeSession(bright_square)

    FaceDetector(session).detect(np.full((height, width, 3), 255, dtype=np.uint8))

    inside = session.blobs[1][0, 0] > 0
    assert inside[: filled[0], : filled[1]].all()
    assert inside.sum() == filled[0] * filled[1]


def test_an_extreme_aspect_ratio_still_runs():
    assert FaceDetector(FakeSession(bright_square)).detect(blank(2000, 4)) == []


def test_box_and_landmarks_come_back_in_image_pixels():
    session = FakeSession(at_size(640, (0.8, (100, 120, 180, 220))))

    (face,) = FaceDetector(session).detect(blank(1280, 1280))

    np.testing.assert_allclose(face.box, (200, 240, 360, 440), atol=1e-3)
    assert face.score == pytest.approx(0.8)
    assert face.landmarks.shape == (5, 2)
    np.testing.assert_allclose(face.landmarks[0], (248, 320), atol=1e-3)
    np.testing.assert_allclose(face.landmarks[4], (304, 400), atol=1e-3)


@pytest.mark.parametrize("score, found", [(0.5, 1), (0.499, 0)])
def test_detection_threshold_is_one_half(score, found):
    session = FakeSession(at_size(640, (score, (100, 100, 200, 200))))

    assert len(FaceDetector(session).detect(blank())) == found


def test_the_same_face_at_both_sizes_is_kept_once_with_the_better_score():
    def find(blob):
        if blob.shape[2] == 128:
            return [(0.95, (20, 20, 40, 40))]
        return [(0.7, (102, 102, 202, 202))]

    (face,) = FaceDetector(FakeSession(find)).detect(blank())

    assert face.score == pytest.approx(0.95)
    np.testing.assert_allclose(face.box, (100, 100, 200, 200), atol=1e-3)


def test_equal_scores_keep_the_small_sizes_box_like_insightface():
    # InsightFace reverses the order when it merges the sizes and again when it
    # suppresses, so of two equal scores the 128x128 candidate comes first.
    def find(blob):
        if blob.shape[2] == 128:
            return [(0.75, (20, 20, 40, 40))]
        return [(0.75, (104, 104, 204, 204))]

    (face,) = FaceDetector(FakeSession(find)).detect(blank())

    np.testing.assert_allclose(face.box, (100, 100, 200, 200), atol=1e-3)
    np.testing.assert_allclose(face.landmarks[0], (130, 140), atol=1e-3)


def test_suppression_keeps_overlap_up_to_the_limit():
    # Widths count pixels inclusively, as InsightFace does: 10x10 boxes.
    boxes = np.array([[0, 0, 9, 9], [5, 0, 14, 9], [2, 0, 11, 9]], dtype=np.float32)

    # Overlap with the first: 50/150 = 0.33 (kept) and 80/120 = 0.67 (dropped).
    assert non_max_suppression(boxes, np.array([0.9, 0.8, 0.7]), 0.4) == [0, 1]


def test_the_largest_face_wins_over_the_most_certain():
    small = Face(np.array([0, 0, 10, 10]), np.zeros((5, 2)), 0.99)
    large = Face(np.array([0, 0, 30, 20]), np.zeros((5, 2)), 0.55)

    assert largest_face([small, large]) is large


def test_a_face_found_at_once_uses_the_image_itself():
    image = blank()
    image[200:300, 200:300] = 255

    faces, searched = find_faces(FaceDetector(FakeSession(bright_square)), image)

    assert len(faces) == 1
    assert searched is image


@pytest.mark.parametrize("found_at, padded", [(150, (150, 300)), (200, (200, 400))])
def test_a_missed_face_is_searched_again_with_a_border(found_at, padded):
    shapes = []

    class Detector:
        def detect(self, image):
            shapes.append(image.shape[:2])
            return ["face"] if image.shape[0] >= found_at else []

    image = np.arange(100 * 200 * 3, dtype=np.uint32).reshape(100, 200, 3)
    image = (image % 251).astype(np.uint8)

    faces, searched = find_faces(Detector(), image)

    assert faces == ["face"]
    assert searched.shape[:2] == padded == shapes[-1]
    top, left = (padded[0] - 100) // 2, (padded[1] - 200) // 2
    np.testing.assert_array_equal(searched[top : top + 100, left : left + 200], image)
    np.testing.assert_array_equal(searched[0, 0], image[0, 0])
    np.testing.assert_array_equal(searched[-1, -1], image[-1, -1])


def test_no_face_after_both_borders():
    session = FakeSession(bright_square)

    faces, _ = find_faces(FaceDetector(session), blank())

    assert faces == []
    assert len(session.blobs) == 6
