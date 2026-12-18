"""Kiko Likeness Score node for ComfyUI."""

from typing import Any, Dict, List, Optional, Tuple

import torch

from ...base.base_node import ComfyAssetsBaseNode
from .logic import (
    NO_STYLE,
    add_strips,
    best_index,
    build_report,
    image_names,
    score_images,
)
from .models import ADAFACE, DETECTOR, DINOV2, ensure_model
from .runtime import require
from .style import score_style

LIKENESS_PACKAGES = ("cv2", "onnxruntime")
STYLE_PACKAGES = ("transformers",)
LARGEST = "largest"
BEST_MATCH = "best match"
FACE_CHOICES = (LARGEST, BEST_MATCH)


def require_images(**batches: torch.Tensor) -> None:
    """Refuse a batch of nothing."""
    for name, batch in batches.items():
        if batch.shape[0] == 0:
            raise ValueError(f"'{name}' has no images")


def require_picked(**batches: torch.Tensor) -> None:
    """Refuse the 1x1 image the Local Image Loader gives when nothing is picked."""
    for name, batch in batches.items():
        if tuple(batch.shape[1:3]) == (1, 1):
            raise ValueError(
                f"'{name}' is a 1x1 image, which is what the Local Image Loader "
                "gives when nothing is picked. Pick images in the loader."
            )


def require_face_choice(face: str) -> None:
    """Refuse a value that is not in the dropdown."""
    if face not in FACE_CHOICES:
        choices = ", ".join(map(repr, FACE_CHOICES))
        raise ValueError(f"'face' is {face!r}. It must be one of {choices}.")


def require_best_from(best_from: int, count: int) -> None:
    """Refuse a value that leaves no image to be the best."""
    if not 0 <= best_from < count:
        images = "1 image" if count == 1 else f"{count} images"
        raise ValueError(
            f"'best_from' is {best_from}, but there are {images} to score, counted "
            f"from 0. It can be 0 to {count - 1}."
        )


class KikoLikenessScoreNode(ComfyAssetsBaseNode):
    """Score each image's face against reference photos, and its look on request."""

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "reference": (
                    "IMAGE",
                    {
                        "tooltip": (
                            "One or more real photos of the person. Each must show "
                            "their face."
                        )
                    },
                ),
                "images": (
                    "IMAGE",
                    {
                        "tooltip": (
                            "The images to score. One that is also a reference "
                            "scores too high, because it is compared with itself."
                        )
                    },
                ),
                "annotate": (
                    "BOOLEAN",
                    {
                        "default": True,
                        "tooltip": (
                            "Add a strip with the score in percent below each "
                            "image: green for a match, yellow for borderline, red "
                            "for drift, gray for no face. The style score gets the "
                            "right half of the strip. The best image also gets a "
                            "gold outline, which covers a thin edge of it."
                        ),
                    },
                ),
            },
            "optional": {
                "labels": (
                    "STRING",
                    {
                        "forceInput": True,
                        "tooltip": "One label per image, each on its own line",
                    },
                ),
                "style_reference": (
                    "IMAGE",
                    {
                        "tooltip": (
                            "Optional: the pictures whose look the images are "
                            "compared with, normally the training set. Connect the "
                            "Local Image Loader's refs_preview and pick 32 or more, "
                            "without mask files; fewer read too low."
                        )
                    },
                ),
                # A new widget goes last, so the widget values in saved workflows
                # keep their places.
                "face": (
                    list(FACE_CHOICES),
                    {
                        "default": LARGEST,
                        "tooltip": (
                            "Which face of an image is scored. largest: the biggest "
                            "one, as Fizgig does. best match: the one most like the "
                            "references; use it for pictures with several people. "
                            "It gives the same or a higher score than largest, and "
                            "can flatter an image where a stranger happens to look "
                            "more like the person. It is not Fizgig's number, so do "
                            "not compare the two."
                        ),
                    },
                ),
                "best_from": (
                    "INT",
                    {
                        "default": 0,
                        "min": 0,
                        "tooltip": (
                            "The first image, counted from 0, that can be the best "
                            "one, for best_index and the gold outline. Images "
                            "before it are still scored and reported. "
                            "Set it to 1 when image 0 is a real photo, which would "
                            "win otherwise."
                        ),
                    },
                ),
                "show_labels": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": (
                            "Put each image's label from labels (or 'image N' "
                            "without labels) on a dark band between the image "
                            "and its score strip. Needs annotate on."
                        ),
                    },
                ),
            },
        }

    RETURN_TYPES = ("IMAGE", "FLOAT", "STRING", "INT", "FLOAT")
    RETURN_NAMES = ("images", "scores", "report", "best_index", "style_scores")
    OUTPUT_IS_LIST = (False, True, False, False, True)
    OUTPUT_TOOLTIPS = (
        "The input images; when annotate is on, each with its score strip and the best "
        "one with a gold outline",
        "One likeness score per image, as a list: a cosine similarity, at most 1 and "
        "slightly below 0 for some strangers; -1 for an image without a face",
        "The images ranked by likeness, with the scores in percent and the best marked",
        "Index of the image with the best likeness, counted from 0 over all images; -1 "
        "when no image that counts for best_from has a face",
        "One style score per image, 0-1, as a list; -1 without a style_reference",
    )
    FUNCTION = "score"
    CATEGORY = "🫶 ComfyAssets/💾 Images"
    DESCRIPTION = (
        "Scores how close the face in each image is to reference photos of the "
        "person, the way the Fizgig trainer does: 42% or more is a match, 36% or "
        "more is borderline. With a style_reference it also scores how close each "
        "image is to those pictures' look. Downloads its two face models (about "
        "480 MB) on first use, and DINOv2-base (about 350 MB) the first time a "
        "style_reference is connected. The face models' weights (InsightFace SCRFD "
        "and CVLface AdaFace) are for non-commercial research use only; DINOv2 is "
        "Apache-2.0."
    )

    def score(
        self,
        reference: torch.Tensor,
        images: torch.Tensor,
        annotate: bool,
        labels: Optional[str] = None,
        style_reference: Optional[torch.Tensor] = None,
        face: str = LARGEST,
        best_from: int = 0,
        show_labels: bool = False,
    ) -> Tuple[torch.Tensor, List[float], str, int, List[float]]:
        require_face_choice(face)
        best_match = face == BEST_MATCH
        picked = {"reference": reference}
        packages, models = list(LIKENESS_PACKAGES), [DETECTOR, ADAFACE]
        if style_reference is not None:
            picked["style_reference"] = style_reference
            packages += STYLE_PACKAGES
            models.append(DINOV2)
        require_images(images=images, **picked)
        require_picked(**picked)
        require_best_from(best_from, images.shape[0])
        names = image_names(labels, images.shape[0])
        for module in packages:
            require(module)
        detector, adaface, *dinov2 = [ensure_model(model) for model in models]

        scores = score_images(reference, images, detector, adaface, best_match)
        style, style_count = None, 0
        if style_reference is not None:
            # After AdaFace has left the device, so the two are never there together.
            style = score_style(style_reference, images, dinov2[0])
            style_count = style_reference.shape[0]
        best = best_index(scores, best_from)
        report = build_report(
            names,
            scores,
            reference.shape[0],
            style,
            style_count,
            best_match,
            best_from,
        )
        shown = names if show_labels else None
        annotated = (
            add_strips(images, scores, style, best, shown) if annotate else images
        )
        style_scores = [NO_STYLE] * len(scores) if style is None else style
        return annotated, scores, report, best, style_scores
