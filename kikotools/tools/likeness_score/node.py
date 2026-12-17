"""Kiko Likeness Score node for ComfyUI."""

from typing import Any, Dict, List, Optional, Tuple

import torch

from ...base.base_node import ComfyAssetsBaseNode
from .logic import add_strips, best_index, build_report, image_names, score_images
from .models import ADAFACE, DETECTOR, ensure_model
from .runtime import OPTIONAL_PACKAGES, require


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


class KikoLikenessScoreNode(ComfyAssetsBaseNode):
    """Score how close the face in each image is to a person's reference photos."""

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
                            "Add a strip with the score below each image: green for "
                            "a match, yellow for borderline, red for drift, gray "
                            "for no face"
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
            },
        }

    RETURN_TYPES = ("IMAGE", "FLOAT", "STRING", "INT")
    RETURN_NAMES = ("images", "scores", "report", "best_index")
    OUTPUT_IS_LIST = (False, True, False, False)
    OUTPUT_TOOLTIPS = (
        "The input images, each with its score strip when annotate is on",
        "One score per image, as a list; -1 for an image without a face",
        "The images ranked by score",
        "Index of the best image, from 0; -1 when no image has a face",
    )
    FUNCTION = "score"
    CATEGORY = "🫶 ComfyAssets/💾 Images"
    DESCRIPTION = (
        "Scores how close the face in each image is to reference photos of the "
        "person, the way the Fizgig trainer does: 0.42 or more is a match, 0.36 or "
        "more is borderline. Downloads its two models (about 480 MB) on first use. "
        "Their weights (InsightFace SCRFD and CVLface AdaFace) are for "
        "non-commercial research use only."
    )

    def score(
        self,
        reference: torch.Tensor,
        images: torch.Tensor,
        annotate: bool,
        labels: Optional[str] = None,
    ) -> Tuple[torch.Tensor, List[float], str, int]:
        require_images(reference=reference, images=images)
        require_picked(reference=reference)
        names = image_names(labels, images.shape[0])
        for module in OPTIONAL_PACKAGES:
            require(module)

        scores = score_images(
            reference, images, ensure_model(DETECTOR), ensure_model(ADAFACE)
        )
        report = build_report(names, scores, reference.shape[0])
        annotated = add_strips(images, scores) if annotate else images
        return annotated, scores, report, best_index(scores)
