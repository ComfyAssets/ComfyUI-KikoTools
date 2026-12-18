"""Cutting a label to a width: bounded work, the ellipsis counted, tiny widths."""

import math

import pytest
from PIL import Image, ImageDraw

from kikotools.tools.likeness_score import logic


def width_of(text, font):
    return ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(text, font=font)


@pytest.fixture
def measured(monkeypatch):
    """Every textlength call, as the text measured."""
    calls = []
    real = ImageDraw.ImageDraw.textlength

    def counting(self, text, *args, **kwargs):
        calls.append(text)
        return real(self, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "textlength", counting)
    return calls


def test_a_huge_label_is_cut_in_few_measurements(measured):
    label = "epoch " * 2000  # 12,000 characters
    size = 20

    text, font = logic.fit_text(label, 60, size)

    assert text.endswith(logic.ELLIPSIS)
    assert width_of(text, font) <= 60
    shrinking = size - logic.MIN_FONT_SIZE + 2
    cutting = 2 * math.ceil(math.log2(len(label) + 1)) + 2
    assert len(measured) <= shrinking + cutting


def test_the_cut_keeps_the_longest_prefix_that_fits():
    label = "abcdefghij" * 50

    text, font = logic.fit_text(label, 80, 12)

    kept = text[: -len(logic.ELLIPSIS)]
    assert label.startswith(kept)
    assert width_of(kept + logic.ELLIPSIS, font) <= 80
    longer = label[: len(kept) + 1] + logic.ELLIPSIS
    assert width_of(longer, font) > 80


def test_trailing_spaces_go_before_the_ellipsis():
    # One unit per character: "aaaa " plus the ellipsis is exactly 6 wide.
    assert logic._cut("aaaa bbbb", 6, len) == "aaaa" + logic.ELLIPSIS


@pytest.mark.parametrize("width", [-5, 0, 1])
def test_below_the_ellipsis_width_nothing_is_drawn(width):
    text, font = logic.fit_text("a label far too long", width, 12)

    assert text == ""
    assert font.size == logic.MIN_FONT_SIZE


def test_a_band_too_narrow_for_the_ellipsis_is_plain():
    band = logic._draw_band("a label far too long", 1, 20)

    assert band.shape == (20, 1, 3)
    assert (band == band[0, 0]).all()
