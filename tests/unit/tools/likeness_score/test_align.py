"""Alignment: the least-squares similarity fit and the 112x112 crop."""

import numpy as np
import pytest

from kikotools.tools.likeness_score.align import (
    ARCFACE_TEMPLATE,
    norm_crop,
    similarity_transform,
)


def moved(points, scale=2.5, degrees=20.0, shift=(40.0, -12.0)):
    angle = np.deg2rad(degrees)
    rotation = np.array(
        [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    )
    return scale * points @ rotation.T + np.array(shift)


def apply(matrix, points):
    return points @ matrix[:, :2].T + matrix[:, 2]


def test_fit_recovers_a_known_similarity():
    source = moved(ARCFACE_TEMPLATE)

    matrix = similarity_transform(source, ARCFACE_TEMPLATE)

    assert matrix.shape == (2, 3)
    np.testing.assert_allclose(apply(matrix, source), ARCFACE_TEMPLATE, atol=1e-6)


def assert_least_squares(matrix, source):
    """No nearby rotation, scale and shift maps source closer to the template."""

    def error(candidate):
        return float(((apply(candidate, source) - ARCFACE_TEMPLATE) ** 2).sum())

    assert matrix[0, 0] == pytest.approx(matrix[1, 1])
    assert matrix[0, 1] == pytest.approx(-matrix[1, 0])
    for da, db, dx, dy in np.eye(4) * 1e-3:
        nudge = np.array([[da, -db, dx], [db, da, dy]])
        assert error(matrix + nudge) > error(matrix)
        assert error(matrix - nudge) > error(matrix)


def test_fit_is_least_squares_when_one_landmark_is_off():
    # An outlier-rejecting fit would ignore the moved point; least squares must not.
    source = moved(ARCFACE_TEMPLATE)
    source[2] += (30.0, 10.0)

    assert_least_squares(similarity_transform(source, ARCFACE_TEMPLATE), source)


def test_fit_never_mirrors_the_face():
    mirrored = ARCFACE_TEMPLATE * np.array([-1.0, 1.0])

    matrix = similarity_transform(mirrored, ARCFACE_TEMPLATE)

    assert np.linalg.det(matrix[:, :2]) > 0
    assert_least_squares(matrix, mirrored)


def test_fit_rejects_landmarks_at_one_point():
    with pytest.raises(ValueError, match="same point"):
        similarity_transform(np.ones((5, 2)), ARCFACE_TEMPLATE)


def test_crop_puts_the_landmarks_on_the_template():
    pytest.importorskip("cv2")
    landmarks = np.round(moved(ARCFACE_TEMPLATE, 3.0, 15.0, (150.0, 60.0)))
    image = np.zeros((600, 600, 3), dtype=np.uint8)
    for x, y in landmarks.astype(int):
        image[y - 6 : y + 7, x - 6 : x + 7] = 255

    crop = norm_crop(image, landmarks)

    assert crop.shape == (112, 112, 3)
    assert crop.dtype == np.uint8
    for x, y in np.round(ARCFACE_TEMPLATE).astype(int):
        assert crop[y, x].min() > 200
    assert crop[5, 5].max() == 0
