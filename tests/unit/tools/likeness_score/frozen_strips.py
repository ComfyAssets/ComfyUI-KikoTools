"""add_strips as it was before labels, frozen as an independent reference.

A copy, not an import: a change to the current assembly (how the rows are
stacked, converted or joined) must not change what the show_labels-off tests
expect. Only the drawing primitives, which predate labels, are shared.
"""

import numpy as np
import torch

from kikotools.tools.likeness_score import logic


def add_strips_before_labels(images, scores, style=None, best=-1):
    _, height, width, channels = images.shape
    strip_height = max(
        logic.MIN_STRIP_HEIGHT, round(min(width, height) * logic.STRIP_SHARE)
    )
    looks = [None] * len(scores) if style is None else style
    gold, edge = logic._outline_widths(min(width, height))
    drawn = np.stack(
        [
            logic._draw_strip(
                score, look, width, strip_height, gold + edge if i == best else 0
            )
            for i, (score, look) in enumerate(zip(scores, looks))
        ]
    )
    strips = torch.ones(
        (len(scores), strip_height, width, channels),
        dtype=images.dtype,
        device=images.device,
    )
    strips[..., :3] = torch.from_numpy(drawn).to(strips) / 255
    tiles = torch.cat([images, strips], dim=1)
    if best >= 0:
        logic._draw_outline(tiles[best], gold, edge)
    return tiles
