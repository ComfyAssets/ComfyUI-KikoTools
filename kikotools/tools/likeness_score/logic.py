"""Score faces against reference photos, and show the result.

The score, the verdict limits and the percentages are Fizgig's (Apache-2.0, see
THIRD_PARTY_NOTICES.md): the mean cosine similarity of an image's largest face to
the reference photos, with the cut-offs measured for AdaFace. Scoring the face that
matches best instead is this node's own option. The optional style scores come from
style.py; here they are only shown.
"""

import math
from typing import Any, Callable, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont

from .adaface import embed_face, load_network
from .align import norm_crop
from .detector import Face, FaceDetector, find_faces, largest_face, open_session
from .runtime import check_interrupt, on_comfy_device

MATCH = 0.42
BORDERLINE = 0.36
NO_FACE = -1.0
STYLE_CLOSE = 0.70
STYLE_FAIR = 0.40
NO_STYLE = -1.0
ENOUGH_STYLE_PICTURES = 32  # fewer read clearly lower than a whole training set
BEST_MATCH_HEADER = "Face: best match, the face in each image most like the references"

STRIP_COLORS = {
    "match": (24, 128, 56),
    "borderline": (240, 200, 40),
    "drift": (190, 40, 40),
    "no face": (70, 70, 70),
}
DARK_TEXT_ON = ("borderline",)
STRIP_SHARE = 0.075  # of the image's shorter side
MIN_STRIP_HEIGHT = 16
TEXT_SHARE = 0.52  # of the strip's height; leaves room for an outline below it
MAX_TEXT_SHARE = 0.85  # of the height that an outline leaves free
MIN_FONT_SIZE = 4
LABEL_BAND = (16, 16, 16)  # near black, as the label of KJNodes' AddLabel
LABEL_INK = (240, 240, 240)
TEXT_ROOM = 0.9  # of the width, for the text on a strip or a label band
ELLIPSIS = "…"

GOLD = (218, 150, 20)  # more orange than the yellow of a borderline strip
OUTLINE_INNER_EDGE = (20, 14, 0)
OUTLINE_SHARE = 0.02  # of the image's shorter side
MIN_OUTLINE_WIDTH = 2
INNER_EDGE_SHARE = 0.002
MIN_INNER_EDGE_WIDTH = 1


def to_bgr(image: torch.Tensor) -> np.ndarray:
    """One H x W x C image in 0..1 as the BGR uint8 pixels the detector expects.

    A transparent one is laid on white first, as in Fizgig, so the colors hidden
    under its transparent pixels count for neither score.
    """
    values = image.float().cpu().numpy()
    pixels = np.round(np.clip(values, 0.0, 1.0) * 255.0).astype(np.uint8)
    if pixels.shape[-1] == 4:
        picture = Image.fromarray(pixels)
        white = Image.new("RGBA", picture.size, (255, 255, 255, 255))
        pixels = np.asarray(Image.alpha_composite(white, picture))
    return np.ascontiguousarray(pixels[..., 2::-1])


def face_crops(
    images: Iterable[torch.Tensor], detector: Any
) -> List[Optional[np.ndarray]]:
    """The aligned RGB crop of each image's largest face, or None without a face."""
    crops: List[Optional[np.ndarray]] = []
    for image in images:
        check_interrupt()
        faces, searched = find_faces(detector, to_bgr(image))
        crops.append(_rgb_crop(searched, largest_face(faces)) if faces else None)
    return crops


def every_face_crops(
    images: Iterable[torch.Tensor], detector: Any
) -> List[List[np.ndarray]]:
    """The aligned RGB crops of all faces in each image, the most certain first."""
    crops: List[List[np.ndarray]] = []
    for image in images:
        check_interrupt()
        faces, searched = find_faces(detector, to_bgr(image))
        image_crops = []
        for face in faces:
            check_interrupt()
            image_crops.append(_rgb_crop(searched, face))
        crops.append(image_crops)
    return crops


def _rgb_crop(searched: np.ndarray, face: Face) -> np.ndarray:
    return norm_crop(searched, face.landmarks)[..., ::-1]


def similarity_scores(
    references: Sequence[np.ndarray], faces: Iterable[Sequence[np.ndarray]]
) -> List[float]:
    """The score of each image, given the unit embeddings of its faces.

    A face scores its mean cosine similarity to the references. The image gets the
    highest score of its faces, or NO_FACE when it has none.
    """
    return [
        max(
            (
                float(np.mean([float(face @ reference) for reference in references]))
                for face in image_faces
            ),
            default=NO_FACE,
        )
        for image_faces in faces
    ]


def score_images(
    reference: Iterable[torch.Tensor],
    images: Iterable[torch.Tensor],
    detector_path: str,
    adaface_path: str,
    best_match: bool = False,
) -> List[float]:
    """One score per image; NO_FACE where no face was found.

    The score is the largest face's, or with best_match the highest of all faces. A
    reference photo always counts with its largest face.
    """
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
    if best_match:
        image_crops = every_face_crops(images, detector)
    else:
        largest = face_crops(images, detector)
        image_crops = [[] if crop is None else [crop] for crop in largest]

    net = load_network(adaface_path)
    with on_comfy_device(net) as device:

        def embed(crop: np.ndarray) -> np.ndarray:
            check_interrupt()
            return embed_face(net, crop, device)

        def embed_all(crops: Sequence[np.ndarray]) -> List[np.ndarray]:
            check_interrupt()  # also for an image without a face
            return [embed(crop) for crop in crops]

        references = [embed(crop) for crop in reference_crops if crop is not None]
        # map embeds an image only when its turn to be scored comes, so a cancelled
        # run stops at the next face.
        return similarity_scores(references, map(embed_all, image_crops))


def verdict(score: float) -> str:
    """'match', 'borderline', 'drift' or 'no face'."""
    if score == NO_FACE:
        return "no face"
    if score >= MATCH:
        return "match"
    if score >= BORDERLINE:
        return "borderline"
    return "drift"


def best_index(scores: Sequence[float], best_from: int = 0) -> int:
    """Index of the highest score, the first of equals; -1 without any face.

    Images before best_from do not count, but the index is still over all images.
    """
    if all(score == NO_FACE for score in scores[best_from:]):
        return -1
    return max(range(best_from, len(scores)), key=lambda i: scores[i])


def percentage(score: float) -> str:
    """The score as Fizgig's gallery shows it: a whole percentage, rounded half up."""
    return f"{math.floor(score * 100 + 0.5)}%"


def likeness_percentage(score: float) -> str:
    """Fizgig saves a likeness with four decimals, and shows what it saved."""
    return percentage(round(score, 4))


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


def _style_header(style_count: int) -> List[str]:
    lines = [
        f"Style score: against {_count(style_count, 'style picture')}, green "
        f"{percentage(STYLE_CLOSE)} or more, yellow {percentage(STYLE_FAIR)} or "
        "more, red below"
    ]
    if style_count < ENOUGH_STYLE_PICTURES:
        lines.append(
            f"With fewer than {ENOUGH_STYLE_PICTURES} style pictures the style "
            "score reads low"
        )
    return lines


def _best_from_header(best_from: int) -> str:
    left_out = "image is" if best_from == 1 else f"{best_from} images are"
    return (
        f"Best: chosen from image {best_from} on, counted from 0; the first "
        f"{left_out} left out"
    )


def build_report(
    names: Sequence[str],
    scores: Sequence[float],
    reference_count: int,
    style: Optional[Sequence[float]] = None,
    style_count: int = 0,
    best_match: bool = False,
    best_from: int = 0,
) -> str:
    """The images ranked by likeness, the ones without a face last.

    The best image is marked, and so are the ones before best_from.
    """
    lines = [
        f"Likeness score: {_count(len(scores), 'image')} against "
        f"{_count(reference_count, 'reference photo')}",
        *([BEST_MATCH_HEADER] if best_match else []),
        f"Thresholds: match {percentage(MATCH)} or more, borderline "
        f"{percentage(BORDERLINE)} or more, drift below",
        *([] if style is None else _style_header(style_count)),
        *([_best_from_header(best_from)] if best_from else []),
        "",
    ]
    rank_width = len(str(len(scores))) + 2
    marks = {i: "  (left out of best)" for i in range(best_from)}
    marks[best_index(scores, best_from)] = "  (best)"  # -1 is no image
    ranking = sorted(range(len(scores)), key=lambda i: -scores[i])
    for rank, i in enumerate(ranking, start=1):
        kind = verdict(scores[i])
        if scores[i] == NO_FACE:
            place, result = "-", kind
        else:
            place, result = f"{rank}.", f"{likeness_percentage(scores[i]):>4}  {kind}"
        mark = marks.get(i, "")
        look = "" if style is None else f"style {percentage(style[i]):>4}  "
        lines.append(f"{place:<{rank_width}}{result:<16}  {look}{names[i]}{mark}")
    return "\n".join(lines) + "\n"


def strip_text(score: float) -> str:
    if score == NO_FACE:
        return verdict(score)
    return f"likeness {likeness_percentage(score)}"


def style_text(score: float) -> str:
    return f"style {percentage(score)}"


def style_color(score: float) -> str:
    """The verdict whose strip color Fizgig gives this style score."""
    if score >= STYLE_CLOSE:
        return "match"
    return "borderline" if score >= STYLE_FAIR else "drift"


def _draw_label(
    text: str, kind: str, width: int, height: int, text_size: int
) -> np.ndarray:
    """The text centred on a bar in the verdict's color, smaller if it has to be."""
    bar = Image.new("RGB", (width, height), STRIP_COLORS[kind])
    draw = ImageDraw.Draw(bar)
    size = max(MIN_FONT_SIZE, min(text_size, int(height * MAX_TEXT_SHARE)))
    font = ImageFont.load_default(size=size)
    while size > MIN_FONT_SIZE and draw.textlength(text, font=font) > width * TEXT_ROOM:
        size -= 1
        font = ImageFont.load_default(size=size)
    ink = (0, 0, 0) if kind in DARK_TEXT_ON else (255, 255, 255)
    draw.text((width / 2, height / 2), text, fill=ink, font=font, anchor="mm")
    return np.array(bar)


def fit_text(text: str, width: float, size: int) -> Tuple[str, Any]:
    """The text and a font that fit the width: smaller first, then cut with "…"."""
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    size = max(MIN_FONT_SIZE, size)
    font = ImageFont.load_default(size=size)
    while size > MIN_FONT_SIZE and measure.textlength(text, font=font) > width:
        size -= 1
        font = ImageFont.load_default(size=size)
    if measure.textlength(text, font=font) <= width:
        return text, font
    return _cut(text, width, lambda part: measure.textlength(part, font=font)), font


def _cut(text: str, width: float, length: Callable[[str], float]) -> str:
    """
    The longest prefix that fits with "…" after it, found by halving.

    The measurements grow with log(len(text)), not len(text). Too narrow
    for the ellipsis alone, nothing is drawn.
    """
    if length(ELLIPSIS) > width:
        return ""
    fits, too_long = 0, len(text)
    while too_long - fits > 1:
        middle = (fits + too_long) // 2
        if length(text[:middle] + ELLIPSIS) <= width:
            fits = middle
        else:
            too_long = middle
    return text[:fits].rstrip() + ELLIPSIS


def _draw_band(name: str, width: int, height: int, frame: int = 0) -> np.ndarray:
    """The image's name on a dark band, clear of an outline at its sides.

    The band sits between the image and the score strip, so an outline only
    crosses it at the sides.
    """
    free_width, free_height = max(1, width - 2 * frame), height
    band = Image.new("RGB", (free_width, free_height), LABEL_BAND)
    size = min(int(height * TEXT_SHARE), int(free_height * MAX_TEXT_SHARE))
    text, font = fit_text(name, free_width * TEXT_ROOM, size)
    ImageDraw.Draw(band).text(
        (free_width / 2, free_height / 2), text, fill=LABEL_INK, font=font, anchor="mm"
    )
    drawn = np.pad(np.array(band), ((0, 0), (frame, frame), (0, 0)), mode="edge")
    return drawn[:height, :width]


def _draw_strip(
    score: float, style: Optional[float], width: int, height: int, frame: int = 0
) -> np.ndarray:
    """The likeness, and the style beside it when there is one.

    No text goes where an outline of the width ``frame`` covers the strip: at its
    sides and at the bottom.
    """
    text_size = int(height * TEXT_SHARE)
    free_width, free_height = width - 2 * frame, height - frame
    left = free_width if style is None else free_width // 2
    strip = _draw_label(strip_text(score), verdict(score), left, free_height, text_size)
    if style is not None:
        right = _draw_label(
            style_text(style),
            style_color(style),
            free_width - left,
            free_height,
            text_size,
        )
        strip = np.concatenate([strip, right], axis=1)
    return np.pad(strip, ((0, frame), (frame, frame), (0, 0)), mode="edge")


def _paint_border(area: torch.Tensor, thickness: int, color: Sequence[int]) -> None:
    """Paint the outer pixels of an H x W x C area in place, opaque."""
    if thickness == 0:
        return
    ink = torch.tensor(color).to(area) / 255
    for side in (
        area[:thickness],
        area[-thickness:],
        area[:, :thickness],
        area[:, -thickness:],
    ):
        side[..., :3] = ink
        side[..., 3:] = 1


def _outline_widths(shorter_side: int) -> Tuple[int, int]:
    """The widths of the gold and of its dark inner edge.

    They leave at least one pixel in the middle, so on a tiny image the outline gets
    thinner and then disappears.
    """
    room = (shorter_side - 1) // 2
    gold = min(room, max(MIN_OUTLINE_WIDTH, round(shorter_side * OUTLINE_SHARE)))
    edge = max(MIN_INNER_EDGE_WIDTH, round(shorter_side * INNER_EDGE_SHARE))
    return gold, min(room - gold, edge)


def _draw_outline(tile: torch.Tensor, gold: int, edge: int) -> None:
    """Paint a gold outline with a dark inner edge on an H x W x C tile, in place."""
    height, width = tile.shape[:2]
    _paint_border(tile, gold, GOLD)
    inside = tile[gold : height - gold, gold : width - gold]
    _paint_border(inside, edge, OUTLINE_INNER_EDGE)


def _rows(drawn: List[np.ndarray], like: torch.Tensor) -> torch.Tensor:
    """Drawn RGB rows as a batch in the images' dtype, device and channels."""
    stacked = np.stack(drawn)
    rows = torch.ones(
        (*stacked.shape[:3], like.shape[-1]), dtype=like.dtype, device=like.device
    )
    rows[..., :3] = torch.from_numpy(stacked).to(rows) / 255
    return rows


def add_strips(
    images: torch.Tensor,
    scores: Sequence[float],
    style: Optional[Sequence[float]] = None,
    best: int = -1,
    names: Optional[Sequence[str]] = None,
) -> torch.Tensor:
    """A new batch with a score strip below every image, and its name between the
    two when names are given.

    The strips and bands hide nothing. The outline around the tile of the best
    image, if there is one, covers that tile's outer pixels.
    """
    _, height, width, _ = images.shape
    strip_height = max(MIN_STRIP_HEIGHT, round(min(width, height) * STRIP_SHARE))
    looks = [None] * len(scores) if style is None else style
    gold, edge = _outline_widths(min(width, height))
    frames = [gold + edge if i == best else 0 for i in range(len(scores))]
    strips = [
        _draw_strip(score, look, width, strip_height, frames[i])
        for i, (score, look) in enumerate(zip(scores, looks))
    ]
    parts = [images, _rows(strips, images)]
    if names is not None:
        bands = [
            _draw_band(name, width, strip_height, frames[i])
            for i, name in enumerate(names)
        ]
        parts.insert(1, _rows(bands, images))
    tiles = torch.cat(parts, dim=1)
    if best >= 0:
        _draw_outline(tiles[best], gold, edge)
    return tiles
