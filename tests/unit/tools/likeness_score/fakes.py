"""A stand-in for the SCRFD onnxruntime session, so no model file is needed."""

import numpy as np
import torch

STRIDES = (8, 16, 32)
ANCHORS = 2
LANDMARKS = ((0.3, 0.4), (0.7, 0.4), (0.5, 0.6), (0.35, 0.8), (0.65, 0.8))


def see_through(seed=0):
    """An RGBA picture whose hidden pixels are black, and the same one on white."""
    colors = np.random.default_rng(seed).integers(0, 256, (256, 256, 3), np.uint8)
    alpha = np.zeros((256, 256, 1), np.uint8)  # the left third is hidden
    alpha[:, 85:170] = 100  # the middle shows partly
    alpha[:, 170:] = 255
    colors[:, :85] = 0
    share = alpha / 255
    on_white = np.round(colors * share + 255 * (1 - share)).astype(np.uint8)
    rgba = np.concatenate([colors, alpha], axis=-1)
    return tuple(
        torch.from_numpy(pixels.astype(np.float32) / 255) for pixels in (rgba, on_white)
    )


class FakeSession:
    """Finds the faces that ``find(blob)`` names.

    ``find`` gets the 1x3xHxW blob and returns (score, (x1, y1, x2, y2)) tuples in
    the blob's pixels. Each face is written at the stride-8 anchor nearest its centre.
    """

    def __init__(self, find):
        self.find = find
        self.blobs = []

    def get_inputs(self):
        return [type("Input", (), {"name": "input.1"})()]

    def run(self, names, feeds):
        assert names is None
        (blob,) = feeds.values()
        self.blobs.append(blob)
        size = blob.shape[2]
        counts = [(size // stride) ** 2 * ANCHORS for stride in STRIDES]
        scores = [np.zeros((n, 1), np.float32) for n in counts]
        boxes = [np.zeros((n, 4), np.float32) for n in counts]
        points = [np.zeros((n, 10), np.float32) for n in counts]
        for score, box in self.find(blob):
            self._write(scores[0], boxes[0], points[0], size, score, box)
        return [*scores, *boxes, *points]

    @staticmethod
    def _write(scores, boxes, points, size, score, box):
        stride, cells = STRIDES[0], size // STRIDES[0]
        x1, y1, x2, y2 = box
        column = min(int((x1 + x2) / 2 / stride), cells - 1)
        row = min(int((y1 + y2) / 2 / stride), cells - 1)
        index = (row * cells + column) * ANCHORS
        while scores[index, 0]:
            index += 1
        x, y = column * stride, row * stride
        scores[index] = score
        boxes[index] = np.array([x - x1, y - y1, x2 - x, y2 - y]) / stride
        for i, (u, v) in enumerate(LANDMARKS):
            points[index, 2 * i] = (x1 + u * (x2 - x1) - x) / stride
            points[index, 2 * i + 1] = (y1 + v * (y2 - y1) - y) / stride


def bright_square(blob):
    """One face around the pixels that are near white, or none."""
    rows, columns = np.where(blob[0].min(axis=0) > 0.9)
    if not len(rows):
        return []
    box = (columns.min(), rows.min(), columns.max() + 1, rows.max() + 1)
    return [(0.9, box)]


def at_size(size, *faces):
    """The same faces on every image, but only at one input size."""
    return lambda blob: list(faces) if blob.shape[2] == size else []
