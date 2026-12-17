"""Align a face to the 5-point ArcFace template, as InsightFace's norm_crop does.

The template and the crop call come from InsightFace's ``utils/face_align.py`` (MIT,
see THIRD_PARTY_NOTICES.md). InsightFace fits with scikit-image's
SimilarityTransform; this is the same least-squares fit (Umeyama, 1991) in numpy.
``cv2.estimateAffinePartial2D`` is not a substitute: it drops outliers.
"""

import numpy as np

from .runtime import require

CROP_SIZE = 112
ARCFACE_TEMPLATE = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ]
)


def similarity_transform(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """The 2x3 rotation, uniform scale and shift that best map source to target."""
    source = np.asarray(source, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    source_mean, target_mean = source.mean(axis=0), target.mean(axis=0)
    centred = source - source_mean
    variance = (centred**2).sum() / len(source)
    if variance == 0:
        raise ValueError("The face landmarks are all at the same point.")
    covariance = (target - target_mean).T @ centred / len(source)
    u, singular, vt = np.linalg.svd(covariance)
    # Keep it a rotation: a mirrored face must not be flipped back.
    signs = np.array([1.0, np.sign(np.linalg.det(u) * np.linalg.det(vt))])
    linear = (u * signs) @ vt * (singular @ signs / variance)
    return np.column_stack([linear, target_mean - linear @ source_mean])


def norm_crop(image: np.ndarray, landmarks: np.ndarray) -> np.ndarray:
    """The 112x112 crop with the five landmarks on the ArcFace template."""
    cv2 = require("cv2")
    matrix = similarity_transform(landmarks, ARCFACE_TEMPLATE)
    crop: np.ndarray = cv2.warpAffine(
        image, matrix, (CROP_SIZE, CROP_SIZE), borderValue=0.0
    )
    return crop
