"""Score faces against reference photos, and show the result.

The score and the verdict limits are Fizgig's (Apache-2.0, see
THIRD_PARTY_NOTICES.md): the mean cosine similarity of an image's largest face to
the reference photos, with the cut-offs measured for AdaFace.
"""

import math
from typing import Any, Iterable, List, Optional, Sequence

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont

from .adaface import embed_face, load_network
from .align import norm_crop
from .detector import FaceDetector, find_faces, largest_face, open_session
from .runtime import check_interrupt, on_comfy_device

MATCH = 0.42
BORDERLINE = 0.36
NO_FACE = -1.0

STRIP_COLORS = {
    "match": (24, 128, 56),
    "borderline": (240, 200, 40),
    "drift": (190, 40, 40),
    "no face": (70, 70, 70),
}
DARK_TEXT_ON = ("borderline",)
STRIP_SHARE = 0.06  # of the image's shorter side
MIN_STRIP_HEIGHT = 16
TEXT_SHARE = 0.65  # of the strip's height
MIN_FONT_SIZE = 4


def to_bgr(image: torch.Tensor) -> np.ndarray:
    """One H x W x C image in 0..1 as the BGR uint8 pixels the detector expects."""
    rgb = image[..., :3].float().cpu().numpy()
    pixels = np.round(np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8)
    return np.ascontiguousarray(pixels[..., ::-1])


def face_crops(
    images: Iterable[torch.Tensor], detector: Any
) -> List[Optional[np.ndarray]]:
    """The aligned RGB crop of each image's largest face, or None without a face."""
    crops: List[Optional[np.ndarray]] = []
    for image in images:
        check_interrupt()
        faces, searched = find_faces(detector, to_bgr(image))
        if not faces:
            crops.append(None)
            continue
        crop = norm_crop(searched, largest_face(faces).landmarks)
        crops.append(crop[..., ::-1])
    return crops


def similarity_scores(
    references: Sequence[np.ndarray], faces: Iterable[Optional[np.ndarray]]
) -> List[float]:
    """Mean cosine similarity of each unit embedding to the references' ones."""
    return [
        (
            NO_FACE
            if face is None
            else float(np.mean([float(face @ reference) for reference in references]))
        )
        for face in faces
    ]


def score_images(
    reference: Iterable[torch.Tensor],
    images: Iterable[torch.Tensor],
    detector_path: str,
    adaface_path: str,
) -> List[float]:
    """One score per image; NO_FACE where no face was found."""
    detector = FaceDetector(open_session(detector_path))
    reference_crops = face_crops(reference, detector)
    missing = [i for i, crop in enumerate(reference_crops) if crop is None]
    if missing:
        photos = "photo" if len(missing) == 1 else "photos"
        raise ValueError(
            f"No face was found in reference {photos} "
            f"{', '.join(map(str, missing))} (index 0 is the first). Every "
            "reference photo must show the person's face."
        )
    image_crops = face_crops(images, detector)

    net = load_network(adaface_path)
    with on_comfy_device(net) as device:

        def embed(crop: Optional[np.ndarray]) -> Optional[np.ndarray]:
            check_interrupt()
            return None if crop is None else embed_face(net, crop, device)

        references = [embed(crop) for crop in reference_crops]
        faces = [embed(crop) for crop in image_crops]
    return similarity_scores(references, faces)


def verdict(score: float) -> str:
    """'match', 'borderline', 'drift' or 'no face'."""
    if score == NO_FACE:
        return "no face"
    if score >= MATCH:
        return "match"
    if score >= BORDERLINE:
        return "borderline"
    return "drift"


def best_index(scores: Sequence[float]) -> int:
    """Index of the highest score, the first of equals; -1 when no image has a face."""
    if all(score == NO_FACE for score in scores):
        return -1
    return max(range(len(scores)), key=lambda i: scores[i])


def percentage(score: float) -> str:
    """The score as Fizgig's gallery shows it: a whole percentage, rounded half up."""
    return f"{math.floor(score * 100 + 0.5)}%"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")


def image_names(labels: Optional[str], count: int) -> List[str]:
    """One name per image: its label, or "image N" counted from 0 like best_index."""
    numbered = [f"image {i}" for i in range(count)]
    if not labels or not labels.strip():
        return numbered
    lines = [line.strip() for line in labels.split("\n")]
    if not lines[-1]:
        lines.pop()  # the newline that ends the last label
    if len(lines) != count:
        raise ValueError(
            f"There are {_count(len(lines), 'label')} for {_count(count, 'image')}. "
            "Give one label per image, each on its own line, or none."
        )
    return [line or number for line, number in zip(lines, numbered)]


def build_report(
    names: Sequence[str], scores: Sequence[float], reference_count: int
) -> str:
    """The images ranked by score, the ones without a face last."""
    lines = [
        f"Likeness score: {_count(len(scores), 'image')} against "
        f"{_count(reference_count, 'reference photo')}",
        f"Thresholds: match {percentage(MATCH)} or more, borderline "
        f"{percentage(BORDERLINE)} or more, drift below",
        "",
    ]
    rank_width = len(str(len(scores))) + 2
    ranking = sorted(range(len(scores)), key=lambda i: -scores[i])
    for rank, i in enumerate(ranking, start=1):
        kind = verdict(scores[i])
        if scores[i] == NO_FACE:
            place, result = "-", kind
        else:
            place, result = f"{rank}.", f"{percentage(scores[i]):>4}  {kind}"
        lines.append(f"{place:<{rank_width}}{result:<16}  {names[i]}")
    return "\n".join(lines) + "\n"


def strip_text(score: float) -> str:
    return verdict(score) if score == NO_FACE else f"likeness {percentage(score)}"


def _draw_strip(score: float, width: int, height: int) -> np.ndarray:
    """One strip in its verdict's color with the score centred on it."""
    kind, text = verdict(score), strip_text(score)
    strip = Image.new("RGB", (width, height), STRIP_COLORS[kind])
    draw = ImageDraw.Draw(strip)
    size = max(MIN_FONT_SIZE, int(height * TEXT_SHARE))
    font = ImageFont.load_default(size=size)
    while size > MIN_FONT_SIZE and draw.textlength(text, font=font) > width * 0.9:
        size -= 1
        font = ImageFont.load_default(size=size)
    ink = (0, 0, 0) if kind in DARK_TEXT_ON else (255, 255, 255)
    draw.text((width / 2, height / 2), text, fill=ink, font=font, anchor="mm")
    return np.array(strip)


def add_strips(images: torch.Tensor, scores: Sequence[float]) -> torch.Tensor:
    """The batch with a score strip added below every image, so nothing is hidden."""
    _, height, width, channels = images.shape
    strip_height = max(MIN_STRIP_HEIGHT, round(min(width, height) * STRIP_SHARE))
    drawn = np.stack([_draw_strip(score, width, strip_height) for score in scores])
    strips = torch.ones(
        (len(scores), strip_height, width, channels),
        dtype=images.dtype,
        device=images.device,
    )
    strips[..., :3] = torch.from_numpy(drawn).to(strips) / 255
    return torch.cat([images, strips], dim=1)
