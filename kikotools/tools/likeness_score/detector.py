"""SCRFD face detection (InsightFace buffalo_l's det_10g.onnx) on onnxruntime.

The pre- and post-processing are ported from InsightFace 2.1's
``model_zoo/retinaface.py`` (MIT) with the FaceAnalysis defaults, and the padded
retry from Fizgig's ``face_utils.py`` (Apache-2.0). Both are credited in
THIRD_PARTY_NOTICES.md. A score is only comparable with Fizgig's while the input
sizes, rounding, thresholds and padding here stay the same as theirs.
"""

from typing import Any, List, NamedTuple, Tuple

import numpy as np

from .runtime import require

INPUT_SIZES = (128, 640)
STRIDES = (8, 16, 32)
ANCHORS_PER_CELL = 2
SCORE_THRESHOLD = 0.5
OVERLAP_THRESHOLD = 0.4
PIXEL_MEAN = 127.5
PIXEL_SCALE = 128.0
RETRY_PADDING = (0.25, 0.5)
# The file declares 640x640 output shapes, so the 128x128 pass warns on every image.
LOG_ERRORS_ONLY = 3

Candidates = Tuple[np.ndarray, np.ndarray, np.ndarray]


class Face(NamedTuple):
    """One detected face, in the pixels of the image it was found in."""

    box: np.ndarray  # x1, y1, x2, y2
    landmarks: np.ndarray  # 5 x (x, y): eyes, nose, mouth corners
    score: float


def open_session(path: str) -> Any:
    """The detector on the CPU: ComfyUI cannot manage onnxruntime's VRAM."""
    onnxruntime = require("onnxruntime")
    options = onnxruntime.SessionOptions()
    options.log_severity_level = LOG_ERRORS_ONLY
    return onnxruntime.InferenceSession(
        path, sess_options=options, providers=["CPUExecutionProvider"]
    )


class FaceDetector:
    """Find faces in BGR uint8 images with an SCRFD onnxruntime session."""

    def __init__(self, session: Any):
        self.session = session
        self.input_name = session.get_inputs()[0].name

    def detect(self, image: np.ndarray) -> List[Face]:
        """Every face, most certain first, from both input sizes together."""
        found = [self._candidates(image, size) for size in INPUT_SIZES]
        scores, boxes, landmarks = _best_first(found)
        keep = non_max_suppression(boxes, scores, OVERLAP_THRESHOLD)
        return [Face(boxes[i], landmarks[i], float(scores[i])) for i in keep]

    def _candidates(self, image: np.ndarray, size: int) -> Candidates:
        blob, scale = _fit_to_square(image, size)
        outputs = self.session.run(None, {self.input_name: blob})
        levels = len(STRIDES)
        parts = [
            _decode(size, stride, *outputs[level::levels])
            for level, stride in enumerate(STRIDES)
        ]
        scores, boxes, landmarks = _best_first(parts)
        return scores, boxes / scale, landmarks / scale


def _best_first(parts: List[Candidates]) -> Candidates:
    """The parts joined and sorted by score.

    InsightFace sorts for each input size, again for both together and again in the
    suppression. Each sort reverses equal scores, so all three are needed to keep
    the same one of two equally certain boxes.
    """
    scores, boxes, landmarks = (np.concatenate(part) for part in zip(*parts))
    order = scores.argsort()[::-1]
    return scores[order], boxes[order], landmarks[order]


def _fit_to_square(image: np.ndarray, size: int) -> Tuple[np.ndarray, float]:
    """The network input, with the image in its top-left corner, and the scale."""
    height, width = image.shape[:2]
    ratio = height / width
    if ratio > 1:
        new_height, new_width = size, max(1, int(size / ratio))
    else:
        new_height, new_width = max(1, int(size * ratio)), size
    canvas = np.zeros((size, size, 3), dtype=np.uint8)
    canvas[:new_height, :new_width] = require("cv2").resize(
        image, (new_width, new_height)
    )
    rgb = canvas[..., ::-1].astype(np.float32)
    blob = ((rgb - PIXEL_MEAN) / PIXEL_SCALE).transpose(2, 0, 1)[None]
    return np.ascontiguousarray(blob, dtype=np.float32), new_height / height


def _decode(
    size: int,
    stride: int,
    scores: np.ndarray,
    distances: np.ndarray,
    offsets: np.ndarray,
) -> Candidates:
    """One stride's certain candidates, in the network input's pixels."""
    cells = size // stride
    rows, columns = np.mgrid[:cells, :cells]
    centres = np.stack([columns, rows], axis=-1).reshape(-1, 2) * stride
    centres = np.repeat(centres, ANCHORS_PER_CELL, axis=0).astype(np.float32)

    scores = scores.reshape(-1)
    certain = scores >= SCORE_THRESHOLD
    centres = centres[certain]
    distances = distances.reshape(-1, 4)[certain] * stride
    offsets = offsets.reshape(-1, 5, 2)[certain] * stride
    boxes = np.hstack([centres - distances[:, :2], centres + distances[:, 2:]])
    return scores[certain], boxes, centres[:, None] + offsets


def non_max_suppression(
    boxes: np.ndarray, scores: np.ndarray, limit: float
) -> List[int]:
    """Indices to keep, best score first, dropping boxes that overlap a better one."""
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        best, rest = order[0], order[1:]
        keep.append(int(best))
        width = np.minimum(x2[best], x2[rest]) - np.maximum(x1[best], x1[rest]) + 1
        height = np.minimum(y2[best], y2[rest]) - np.maximum(y1[best], y1[rest]) + 1
        shared = np.maximum(0.0, width) * np.maximum(0.0, height)
        order = rest[shared / (areas[best] + areas[rest] - shared) <= limit]
    return keep


def largest_face(faces: List[Face]) -> Face:
    """The face with the largest box, whatever its score."""

    def area(face: Face) -> float:
        x1, y1, x2, y2 = face.box
        return float((x2 - x1) * (y2 - y1))

    return max(faces, key=area)


def find_faces(detector: Any, image: np.ndarray) -> Tuple[List[Face], np.ndarray]:
    """The faces and the image they were found in.

    A face that fills the frame is larger than the detector's anchors, so an image
    without one is searched again with a border of its edge pixels. The landmarks
    then belong to the bordered image, which is what the crop must be taken from.
    """
    faces = detector.detect(image)
    if faces:
        return faces, image
    cv2 = require("cv2")
    height, width = image.shape[:2]
    for share in RETRY_PADDING:
        y, x = int(height * share), int(width * share)
        padded = cv2.copyMakeBorder(image, y, y, x, x, cv2.BORDER_REPLICATE)
        faces = detector.detect(padded)
        if faces:
            return faces, padded
    return [], image
