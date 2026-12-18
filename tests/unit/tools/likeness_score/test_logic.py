"""Scoring, verdicts, the report and the strip under each image."""

import numpy as np
import pytest
import torch

from kikotools.tools.likeness_score import logic

from .fakes import FakeSession, bright_square, see_through

GREEN, YELLOW, RED = (
    logic.STRIP_COLORS[name] for name in ("match", "borderline", "drift")
)


# --- images -----------------------------------------------------------------


def test_pixels_are_rounded_and_reordered_to_bgr():
    image = torch.tensor([[[0.999, 0.5, 0.001]]])

    pixels = logic.to_bgr(image)

    assert pixels.dtype == np.uint8
    # 254.7, 127.5 and 0.3: truncating would give 254, 127 and 0.
    np.testing.assert_array_equal(pixels[0, 0], [0, 128, 255])


def test_every_eight_bit_value_survives_the_round_trip():
    values = torch.arange(256, dtype=torch.float32) / 255
    image = values[None, :, None].expand(1, 256, 3)

    np.testing.assert_array_equal(logic.to_bgr(image)[0, :, 0], np.arange(256))


def test_out_of_range_values_are_clipped():
    image = torch.tensor([[[1.5, -0.5, 0.0]]])

    np.testing.assert_array_equal(logic.to_bgr(image)[0, 0], [0, 0, 255])


def test_a_transparent_picture_is_laid_on_white():
    rgba, on_white = see_through()

    pixels = logic.to_bgr(rgba)

    np.testing.assert_array_equal(pixels, logic.to_bgr(on_white))
    assert pixels[:, :85].min() == 255


# --- crops ------------------------------------------------------------------


@pytest.fixture
def detector():
    pytest.importorskip("cv2")
    from kikotools.tools.likeness_score.detector import FaceDetector

    return FaceDetector(FakeSession(bright_square))


def test_crops_are_rgb_and_none_without_a_face(detector):
    with_face = torch.zeros(640, 640, 3)
    with_face[200:300, 200:300] = torch.tensor([1.0, 0.98, 0.96])

    crop, nothing = logic.face_crops([with_face, torch.zeros(640, 640, 3)], detector)

    assert nothing is None
    assert crop.shape == (112, 112, 3)
    np.testing.assert_array_equal(crop[60, 56], [255, 250, 245])


def test_a_face_crop_does_not_show_hidden_pixels():
    pytest.importorskip("cv2")
    from kikotools.tools.likeness_score.detector import Face

    class Detector:
        def detect(self, image):
            points = [[95, 100], [160, 100], [128, 130], [100, 160], [155, 160]]
            return [Face(np.array([64, 64, 192, 192]), np.float32(points), 0.9)]

    from_rgba, from_white = logic.face_crops(see_through(), Detector())

    np.testing.assert_array_equal(from_rgba, from_white)


def test_a_bordered_search_crops_from_the_bordered_image():
    pytest.importorskip("cv2")
    from kikotools.tools.likeness_score.detector import Face

    class Detector:
        """Sees the square only once the first border is there."""

        def detect(self, image):
            if image.shape[0] < 300:
                return []
            assert image[60:140, 60:140].min() == 255
            points = [[84, 92], [116, 92], [100, 108], [88, 124], [112, 124]]
            box = np.array([60, 60, 140, 140])
            return [Face(box, np.array(points, dtype=np.float32), 0.9)]

    image = torch.zeros(200, 200, 3)
    image[10:90, 10:90] = 1.0

    (crop,) = logic.face_crops([image], Detector())

    assert crop[60, 56].min() == 255


class TwoFaces:
    """A large face and a smaller, more certain one, once the image is wide enough."""

    POINTS = np.float32([[0.3, 0.4], [0.7, 0.4], [0.5, 0.6], [0.35, 0.8], [0.65, 0.8]])

    def __init__(self, min_width=0):
        self.min_width = min_width

    def detect(self, image):
        from kikotools.tools.likeness_score.detector import Face

        if image.shape[1] < self.min_width:
            return []
        corner = np.array([image.shape[1] // 2, image.shape[0] // 2])
        return [
            Face(np.array([*start, *(start + size)]), start + size * self.POINTS, score)
            for start, size, score in ((corner + 10, 40, 0.9), (corner - 90, 80, 0.6))
        ]


def two_faces():
    """A 200x200 picture with TwoFaces' large face in gray and the small in white."""
    image = torch.zeros(200, 200, 3)
    image[10:90, 10:90] = 0.4
    image[110:150, 110:150] = 1.0
    return image


# The border is 25% on each side: 200 pixels become 300, around the same centre.
@pytest.mark.parametrize("min_width", [0, 300])
def test_every_face_of_an_image_is_cropped(min_width):
    pytest.importorskip("cv2")

    crops = logic.every_face_crops([two_faces()], TwoFaces(min_width))

    assert [[crop[60, 56].tolist() for crop in faces] for faces in crops] == [
        [[255, 255, 255], [102, 102, 102]]
    ]


def test_an_image_without_a_face_has_no_crops(detector):
    assert logic.every_face_crops([torch.zeros(64, 64, 3)], detector) == [[]]


@pytest.mark.parametrize("min_width", [0, 300])
def test_the_single_crop_is_the_largest_face(min_width):
    pytest.importorskip("cv2")

    (crop,) = logic.face_crops([two_faces()], TwoFaces(min_width))

    assert crop[60, 56].tolist() == [102, 102, 102]


def test_the_run_can_be_cancelled_between_images(detector, monkeypatch):
    checks = []

    def cancel_at_the_third():
        checks.append(1)
        if len(checks) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(logic, "check_interrupt", cancel_at_the_third)

    with pytest.raises(KeyboardInterrupt):
        logic.face_crops(torch.zeros(5, 64, 64, 3), detector)

    assert len(detector.session.blobs) == 2 * 6


# --- scores -----------------------------------------------------------------


def test_score_is_the_mean_similarity_to_the_references():
    references = [np.array([1.0, 0.0]), np.array([0.6, 0.8])]
    faces = [[np.array([1.0, 0.0])], [], [np.array([0.0, 1.0])]]

    scores = logic.similarity_scores(references, faces)

    assert scores == pytest.approx([0.8, -1.0, 0.4])
    assert all(type(score) is float for score in scores)


def test_the_face_with_the_highest_mean_similarity_counts():
    references = [np.array([1.0, 0.0]), np.array([0.0, 1.0])]
    # The first is nearest to a single reference, the second to both together.
    faces = [np.array([1.0, 0.0]), np.array([0.8, 0.6]), np.array([-1.0, 0.0])]

    assert logic.similarity_scores(references, [faces]) == pytest.approx([0.7])


@pytest.fixture
def fake_models(monkeypatch):
    """Embeddings come from the crop's first pixel instead of the network."""
    log = []

    def load_network(path):
        log.append(("network", path))
        return "net"

    def embed_face(net, crop, device):
        log.append(("embed", net))
        angle = float(crop)
        return np.array([np.cos(angle), np.sin(angle)])

    monkeypatch.setattr(logic, "open_session", lambda path: FakeSession(bright_square))
    monkeypatch.setattr(logic, "face_crops", lambda images, detector: list(images))
    monkeypatch.setattr(logic, "load_network", load_network)
    monkeypatch.setattr(logic, "embed_face", embed_face)
    return log


def test_each_reference_is_embedded_once(fake_models):
    scores = logic.score_images([0.0, 0.0], [0.0, None, np.pi], "det", "ada")

    assert scores == pytest.approx([1.0, -1.0, -1.0])
    assert fake_models == [("network", "ada")] + [("embed", "net")] * 4


@pytest.fixture
def several_faces(fake_models, monkeypatch):
    """An image is a list of faces, largest first; a reference is its largest face."""
    monkeypatch.setattr(
        logic, "face_crops", lambda images, detector: [faces[0] for faces in images]
    )
    monkeypatch.setattr(
        logic, "every_face_crops", lambda images, detector: list(images)
    )
    return fake_models


def test_the_largest_face_is_scored_by_default(several_faces):
    scores = logic.score_images([[0.0]], [[np.pi, 0.0]], "det", "ada")

    assert scores == pytest.approx([-1.0])
    assert several_faces == [("network", "ada")] + [("embed", "net")] * 2


def test_best_match_scores_every_face_with_one_network_load(several_faces):
    half = np.pi / 2

    scores = logic.score_images(
        [[0.0, np.pi]], [[half, 0.0, np.pi], [], [half]], "det", "ada", best_match=True
    )

    # The reference's second face would have made the first image's score 0.
    assert scores == pytest.approx([1.0, -1.0, 0.0])
    assert several_faces == [("network", "ada")] + [("embed", "net")] * 5


def test_best_match_can_be_cancelled_between_the_faces_of_an_image(
    several_faces, monkeypatch
):
    cancel_at(5, monkeypatch)  # the reference, the image, then its third face

    with pytest.raises(KeyboardInterrupt):
        logic.score_images([[0.0]], [[0.0, 0.1, 0.2]], "det", "ada", best_match=True)

    assert several_faces.count(("embed", "net")) == 3


def cancel_at(count, monkeypatch):
    """Cancel the run at the given interrupt check."""
    checks = []

    def check():
        checks.append(1)
        if len(checks) == count:
            raise KeyboardInterrupt

    monkeypatch.setattr(logic, "check_interrupt", check)


def test_an_image_without_a_face_can_be_cancelled(fake_models, monkeypatch):
    cancel_at(2, monkeypatch)  # the first check is for the reference

    with pytest.raises(KeyboardInterrupt):
        logic.score_images([0.0], [None], "det", "ada")


def test_an_image_is_scored_before_the_next_one_is_embedded(several_faces, monkeypatch):
    # So a cancelled run does not first compare every face of the batch.
    embedded = []
    real = logic.similarity_scores

    def similarity_scores(references, images):
        def seen():
            for faces in images:
                embedded.append(several_faces.count(("embed", "net")))
                yield faces

        return real(references, seen())

    monkeypatch.setattr(logic, "similarity_scores", similarity_scores)

    logic.score_images([[0.0]], [[0.0, 0.1], [0.2]], "det", "ada", best_match=True)

    assert embedded == [3, 4]  # the reference and two faces, then one more


def test_cropping_can_be_cancelled_between_the_faces_of_an_image(monkeypatch):
    cropped = []
    monkeypatch.setattr(logic, "to_bgr", lambda image: image)
    monkeypatch.setattr(
        logic, "find_faces", lambda detector, image: (["a", "b", "c"], image)
    )
    monkeypatch.setattr(logic, "_rgb_crop", lambda image, face: cropped.append(face))
    cancel_at(3, monkeypatch)  # the image, the first face, the second face

    with pytest.raises(KeyboardInterrupt):
        logic.every_face_crops([np.zeros((1, 1, 3))], None)

    assert cropped == ["a"]


def test_the_best_of_only_negative_scores_wins(several_faces):
    far, farther = np.arccos(-0.6), np.arccos(-0.8)

    scores = logic.score_images(
        [[0.0]], [[farther, far]], "det", "ada", best_match=True
    )

    assert scores == pytest.approx([-0.6])


def test_a_reference_without_a_face_is_named(fake_models):
    with pytest.raises(ValueError, match="reference photo 1 .*index 0 is the first"):
        logic.score_images([0.0, None, 0.0], [0.0], "det", "ada")

    assert fake_models == []


def test_every_reference_without_a_face_is_named(fake_models):
    with pytest.raises(ValueError, match="reference photos 0, 2 "):
        logic.score_images([None, 0.0, None], [0.0], "det", "ada")


def test_embedding_can_be_cancelled(fake_models, monkeypatch):
    def cancel():
        raise KeyboardInterrupt

    monkeypatch.setattr(logic, "check_interrupt", cancel)

    with pytest.raises(KeyboardInterrupt):
        logic.score_images([0.0], [0.0], "det", "ada")

    assert ("embed", "net") not in fake_models


# --- verdicts and best ------------------------------------------------------


@pytest.mark.parametrize(
    "score, verdict",
    [
        (0.42, "match"),
        (0.4199, "borderline"),
        (0.36, "borderline"),
        (0.3599, "drift"),
        (-0.05, "drift"),
        (-1.0, "no face"),
    ],
)
def test_verdicts_use_fizgigs_thresholds(score, verdict):
    assert logic.verdict(score) == verdict


@pytest.mark.parametrize(
    "scores, index",
    [([0.1, 0.5, 0.3], 1), ([-1.0, -0.2], 1), ([0.5, 0.5], 0), ([-1.0, -1.0], -1)],
)
def test_best_index(scores, index):
    assert logic.best_index(scores) == index


@pytest.mark.parametrize(
    "scores, best_from, index",
    [
        ([0.9, 0.1, 0.5, 0.3], 1, 2),  # still counted over all images
        ([0.9, 0.5, 0.5], 1, 1),
        ([0.9, 0.1], 0, 0),
        ([0.9, 0.8, 0.1], 2, 2),
        ([0.9, -1.0, -0.2], 1, 2),
        ([0.9, -1.0, -1.0], 1, -1),
    ],
)
def test_images_before_best_from_cannot_be_the_best(scores, best_from, index):
    assert logic.best_index(scores, best_from) == index


# --- percentages ------------------------------------------------------------


@pytest.mark.parametrize(
    "score, percent",
    [
        (0.762, 76),
        (0.125, 13),  # Python's round() gives 12
        (0.765, 77),
        (0.0, 0),
        (1.0, 100),
        (-0.0188, -2),
    ],
)
def test_percentages_round_half_up(score, percent):
    assert logic.percentage(score) == f"{percent}%"


@pytest.mark.parametrize(
    "score, percent", [(0.42494, 42), (0.42496, 43), (0.42499, 43), (0.425, 43)]
)
def test_the_likeness_is_rounded_to_four_places_before_the_percentage(score, percent):
    # Fizgig saves four places, and its gallery rounds what was saved.
    report = logic.build_report(["only"], [score], reference_count=1)

    assert logic.strip_text(score) == f"likeness {percent}%"
    assert f"1.  {percent}%  match" in report


def test_the_four_places_do_not_change_the_verdict_or_the_ranking():
    report = logic.build_report(["a", "b"], [0.41998, 0.41999], reference_count=1)

    assert report.endswith("1.  42%  borderline  b  (best)\n2.  42%  borderline  a\n")


# --- labels -----------------------------------------------------------------


@pytest.mark.parametrize("labels", [None, "", " \n "])
def test_without_labels_images_are_numbered_from_zero(labels):
    assert logic.image_names(labels, 2) == ["image 0", "image 1"]


@pytest.mark.parametrize("labels", ["a\nb c", "a\r\nb c\r\n", " a \nb c\n"])
def test_labels_are_one_per_line(labels):
    assert logic.image_names(labels, 2) == ["a", "b c"]


def test_a_blank_label_keeps_its_place():
    assert logic.image_names("a\n\nc", 3) == ["a", "image 1", "c"]


def test_a_different_label_count_names_both_counts():
    with pytest.raises(ValueError, match="3 labels.* 2 images"):
        logic.image_names("a\nb\nc", 2)


# --- report -----------------------------------------------------------------


def test_report_ranks_the_images():
    names = ["first", "second", "third", "fourth"]

    report = logic.build_report(names, [0.4, -1.0, 0.7312, 0.1], reference_count=3)

    assert report == (
        "Likeness score: 4 images against 3 reference photos\n"
        "Thresholds: match 42% or more, borderline 36% or more, drift below\n"
        "\n"
        "1.  73%  match       third  (best)\n"
        "2.  40%  borderline  first\n"
        "3.  10%  drift       fourth\n"
        "-  no face           second\n"
    )


def test_report_with_style_still_ranks_by_likeness():
    report = logic.build_report(
        ["first", "second", "third"],
        [0.4, -1.0, 0.7312],
        reference_count=3,
        style=[0.9742, 0.05, 0.6],
        style_count=32,
    )

    assert report == (
        "Likeness score: 3 images against 3 reference photos\n"
        "Thresholds: match 42% or more, borderline 36% or more, drift below\n"
        "Style score: against 32 style pictures, green 70% or more, "
        "yellow 40% or more, red below\n"
        "\n"
        "1.  73%  match       style  60%  third  (best)\n"
        "2.  40%  borderline  style  97%  first\n"
        "-  no face           style   5%  second\n"
    )


@pytest.mark.parametrize("count, warns", [(1, True), (31, True), (32, False)])
def test_report_says_that_few_style_pictures_read_low(count, warns):
    report = logic.build_report(
        ["only"], [0.5], reference_count=1, style=[0.5], style_count=count
    )

    assert ("the style score reads low" in report) is warns


def test_report_says_that_the_best_match_was_scored():
    report = logic.build_report(["only"], [0.5], reference_count=1, best_match=True)

    assert report == (
        "Likeness score: 1 image against 1 reference photo\n"
        "Face: best match, the face in each image most like the references\n"
        "Thresholds: match 42% or more, borderline 36% or more, drift below\n"
        "\n"
        "1.  50%  match       only  (best)\n"
    )


def test_report_says_which_images_were_left_out_of_the_best():
    report = logic.build_report(
        ["photo", "other photo", "low", "high", "none"],
        [0.9, 0.1, 0.4, 0.5, -1.0],
        reference_count=1,
        best_from=2,
    )

    assert report == (
        "Likeness score: 5 images against 1 reference photo\n"
        "Thresholds: match 42% or more, borderline 36% or more, drift below\n"
        "Best: chosen from image 2 on, counted from 0; the first 2 images are "
        "left out\n"
        "\n"
        "1.  90%  match       photo  (left out of best)\n"
        "2.  50%  match       high  (best)\n"
        "3.  40%  borderline  low\n"
        "4.  10%  drift       other photo  (left out of best)\n"
        "-  no face           none\n"
    )


def test_report_says_that_one_image_was_left_out():
    report = logic.build_report(["a", "b"], [0.5, 0.4], 1, best_from=1)

    assert "from image 1 on, counted from 0; the first image is left out\n" in report


def test_report_marks_only_the_first_of_equals():
    report = logic.build_report(["a", "b"], [0.5, 0.5], 1)

    assert report.count("(best)") == 1
    assert "a  (best)\n" in report


def test_report_marks_nothing_when_no_image_that_counts_has_a_face():
    report = logic.build_report(["a", "b"], [0.5, -1.0], 1, best_from=1)

    assert "(best)" not in report


def test_report_for_one_image_and_one_reference():
    report = logic.build_report(["only"], [0.5], reference_count=1)

    assert report.startswith("Likeness score: 1 image against 1 reference photo\n")


# --- strips -----------------------------------------------------------------


def strip_of(images, scores):
    annotated = logic.add_strips(images, scores)
    height = images.shape[1]
    assert torch.equal(annotated[:, :height], images)
    return annotated[:, height:]


@pytest.mark.parametrize("width, height", [(512, 768), (1024, 1024), (64, 64)])
def test_strip_goes_below_and_hides_nothing(width, height):
    strip = strip_of(torch.rand(1, height, width, 3), [0.5])

    assert strip.shape[2:] == (width, 3)
    assert 0 < strip.shape[1] < height / 2


@pytest.mark.parametrize(
    "score, color",
    [
        (0.5, GREEN),
        (0.4, YELLOW),
        (0.1, RED),
        (-1.0, logic.STRIP_COLORS["no face"]),
    ],
)
def test_strip_color_shows_the_verdict(score, color):
    strip = strip_of(torch.rand(1, 256, 256, 3), [score])

    corner = (strip[0, 0, 0] * 255).round().int().tolist()
    assert corner == list(color)
    assert (strip[0] - strip[0, 0, 0]).abs().max() > 0.3  # and there is text on it


@pytest.mark.parametrize(
    "style, color",
    [(1.0, GREEN), (0.7, GREEN), (0.6999, YELLOW), (0.4, YELLOW), (0.3999, RED)],
)
def test_the_right_half_shows_the_style_in_its_own_color(style, color):
    images = torch.rand(1, 256, 301, 3)

    annotated = logic.add_strips(images, [0.1], [style])

    assert torch.equal(annotated[:, :256], images)
    strip = (annotated[0, 256:] * 255).round().int()
    assert strip[0, 0].tolist() == strip[0, 149].tolist() == list(RED)
    assert strip[0, 150].tolist() == strip[0, 300].tolist() == list(color)
    for half in (strip[:, :150], strip[:, 150:]):
        assert (half - half[0, 0]).abs().max() > 80  # text on both halves


def test_an_image_without_a_face_still_shows_its_style():
    strip = logic.add_strips(torch.rand(1, 256, 256, 3), [-1.0], [0.9])[0, 256:]

    colors = [(strip[0, x] * 255).round().int().tolist() for x in (0, 255)]
    assert colors == [list(logic.STRIP_COLORS["no face"]), list(GREEN)]


def test_style_text_is_a_percentage():
    assert logic.style_text(0.9742) == "style 97%"


def test_the_strip_colors_look_like_their_names():
    assert GREEN[1] > max(GREEN[0], GREEN[2])
    assert min(YELLOW[0], YELLOW[1]) > 2 * YELLOW[2]
    assert RED[0] > 2 * max(RED[1], RED[2])


def test_strip_text_has_the_score_as_a_percentage():
    assert logic.strip_text(0.762) == "likeness 76%"


def test_strip_text_without_a_face():
    assert logic.strip_text(-1.0) == "no face"


def test_text_fits_a_narrow_image():
    strip = strip_of(torch.zeros(1, 512, 48, 3), [0.4])

    text = (strip[0] - strip[0, 0, 0]).abs().amax(dim=-1) > 0.3
    columns = torch.where(text.any(dim=0))[0]
    assert 0 < columns.min() and columns.max() < 47


def test_strip_keeps_the_batch_dtype_and_an_opaque_alpha():
    images = torch.rand(2, 128, 128, 4, dtype=torch.float64)

    strip = strip_of(images, [0.5, 0.1])

    assert strip.dtype == torch.float64
    assert strip.shape[0] == 2 and (strip[..., 3] == 1).all()  # strip_of: image kept
    assert not torch.equal(strip[0], strip[1])


# --- the outline around the best image ---------------------------------------


GOLD = torch.tensor(logic.GOLD) / 255


def outlined(images, best=0, scores=None, style=None):
    """The tiles without and with the outline."""
    scores = scores or [0.5] * len(images)
    plain = logic.add_strips(images, scores, style)
    return plain, logic.add_strips(images, scores, style, best)


def frame(height, width, thickness):
    """True on the outer pixels of a tile."""
    mask = torch.ones(height, width, dtype=torch.bool)
    mask[thickness : height - thickness, thickness : width - thickness] = False
    return mask


def is_gold(tile):
    return (tile[..., :3] - GOLD.to(tile)).abs().amax(dim=-1) < 1e-3


@pytest.mark.parametrize(
    "height, width, gold, line",
    [(1024, 1024, 10, 2), (1536, 1024, 10, 2), (512, 768, 5, 1), (64, 64, 2, 1)],
)
def test_the_best_tile_gets_a_gold_outline_with_a_dark_inner_edge(
    height, width, gold, line
):
    plain, tiles = outlined(torch.full((1, height, width, 3), 0.5))

    assert tiles.shape == plain.shape
    tall = tiles.shape[1]
    gold_part = frame(tall, width, gold)
    whole = frame(tall, width, gold + line)
    assert torch.equal(is_gold(tiles[0]), gold_part)  # the strip is inside it too
    assert tiles[0][whole & ~gold_part].max() < 0.2
    picture = ~whole[:height]
    assert torch.equal(tiles[0, :height][picture], plain[0, :height][picture])


def test_only_the_best_tile_changes_and_the_input_never_does():
    images = torch.rand(3, 96, 80, 3)
    before = images.clone()

    plain, tiles = outlined(images, best=1)

    assert torch.equal(images, before)
    assert torch.equal(tiles[[0, 2]], plain[[0, 2]])
    assert not torch.equal(tiles[1], plain[1])


def test_without_a_best_image_there_is_no_outline():
    plain, tiles = outlined(torch.rand(2, 64, 64, 3), best=-1)

    assert torch.equal(tiles, plain)


def test_the_outline_is_opaque_and_the_other_pixels_keep_their_alpha():
    images = torch.rand(1, 100, 100, 4, dtype=torch.float64) * 0.5

    plain, tiles = outlined(images)

    edge = frame(tiles.shape[1], 100, 3)
    assert tiles.dtype == torch.float64
    assert (tiles[0][edge][:, 3] == 1).all()
    picture = ~edge[:100]
    assert torch.equal(tiles[0, :100][picture], images[0][picture])
    assert (tiles[0, 100:, :, 3] == 1).all()


@pytest.mark.parametrize("height, width", [(1, 1), (2, 2), (3, 3), (4, 90), (90, 5)])
def test_on_a_tiny_image_the_outline_does_not_meet_itself(height, width):
    plain, tiles = outlined(torch.full((1, height, width, 3), 0.5))

    middle = (tiles.shape[1] // 2, width // 2)
    assert torch.equal(tiles[0][middle], plain[0][middle])
    if width > 2:
        assert is_gold(tiles[0])[0].all() and is_gold(tiles[0])[:, 0].all()


@pytest.mark.parametrize("style", [None, [0.5]])
@pytest.mark.parametrize("height, width", [(128, 128), (1024, 1024), (768, 1344)])
def test_the_outline_does_not_touch_the_strip_text(height, width, style):
    plain, tiles = outlined(torch.zeros(1, height, width, 3), 0, [0.4], style)
    shorter = min(height, width)
    covered = max(2, round(shorter * 0.01)) + max(1, round(shorter * 0.002))

    strip = plain[0, height:]
    inside = tiles[0, height:-covered, covered:-covered]

    def text_pixels(area):  # both halves are yellow
        different = (area - strip[0, 0]).abs().amax(dim=-1) > 0.01
        return area[different]

    assert len(text_pixels(strip)) > 0
    assert torch.equal(text_pixels(inside), text_pixels(strip))  # no pixel is lost


@pytest.mark.parametrize("style", [None, [0.5]])
@pytest.mark.parametrize("size", [(87, 85), (71, 71), (128, 128), (1024, 1024)])
def test_no_strip_text_lies_under_the_outline(size, style, monkeypatch):
    frames = []
    monkeypatch.setattr(
        logic, "_draw_outline", lambda tile, gold, edge: frames.append(gold + edge)
    )

    tiles = logic.add_strips(torch.zeros(1, *size, 3), [0.4], style, best=0)

    (frame,) = frames
    strip = tiles[0, size[0] :]  # yellow in both halves
    covered = torch.ones(strip.shape[:2], dtype=torch.bool)
    covered[:-frame, frame:-frame] = False
    assert (strip[covered] == strip[-1, 0]).all()
    assert not (strip[~covered] == strip[-1, 0]).all()


def test_the_gold_is_not_the_yellow_of_a_borderline_strip():
    red, green, blue = logic.GOLD

    assert red > green > blue
    assert sum(abs(a - b) for a, b in zip(logic.GOLD, YELLOW)) >= 60


# --- the label band between each image and its score strip --------------------


def labelled(images, names, best=-1, scores=None, style=None):
    """The tiles without and with the label band."""
    scores = scores or [0.5] * len(images)
    plain = logic.add_strips(images, scores, style, best)
    return plain, logic.add_strips(images, scores, style, best, names)


def band_height(plain, images):
    return plain.shape[1] - images.shape[1]  # the same as the score strip


def band_rows(tile, plain, images):
    """The rows of a tile that hold its label band, right below the image."""
    top = images.shape[1]
    return tile[top : top + band_height(plain, images)]


@pytest.mark.parametrize("style", [None, [0.5, 0.1]])
def test_the_band_goes_between_the_image_and_its_strip(style):
    images = torch.rand(2, 96, 128, 3)

    plain, tiles = labelled(images, ["epoch 1", "epoch 2"], style=style)

    band = band_height(plain, images)
    assert tiles.shape == (2, plain.shape[1] + band, 128, 3)
    assert torch.equal(tiles[:, :96], images)
    assert torch.equal(tiles[:, 96 + band :], plain[:, 96:])


def test_the_band_is_dark_with_light_text():
    images = torch.rand(1, 256, 256, 3)

    plain, tiles = labelled(images, ["epoch 12"])

    band = (band_rows(tiles[0], plain, images) * 255).round().int()
    assert band[0, 0].tolist() == list(logic.LABEL_BAND)
    assert max(logic.LABEL_BAND) < 40
    assert band.amax().item() > 200  # the text


def test_every_band_has_the_same_height_and_its_own_text():
    images = torch.rand(2, 64, 64, 3)

    plain, tiles = labelled(images, ["a", "a much longer label"])

    assert not torch.equal(
        band_rows(tiles[0], plain, images), band_rows(tiles[1], plain, images)
    )


def test_a_long_label_is_shrunk_and_then_cut():
    text, font = logic.fit_text("x" * 400, 120, 20)

    assert text.endswith("…")
    assert font.size == logic.MIN_FONT_SIZE
    assert logic.fit_text("short", 120, 20)[0] == "short"


def test_a_label_that_fits_after_shrinking_is_whole():
    text, font = logic.fit_text("epoch 1200", 60, 30)

    assert text == "epoch 1200"
    assert font.size < 30


def test_label_text_stays_inside_a_narrow_image():
    images = torch.zeros(1, 512, 48, 3)

    plain, tiles = labelled(images, ["a label far too long for this"])

    band = band_rows(tiles[0], plain, images)
    text = (band - band[0, 0]).abs().amax(dim=-1) > 0.3
    columns = torch.where(text.any(dim=0))[0]
    assert 0 < columns.min() and columns.max() < 47


@pytest.mark.parametrize("size", [(87, 85), (128, 128), (1024, 1024)])
def test_the_outline_covers_the_band_sides_but_not_its_text(size):
    images = torch.zeros(1, *size, 3)

    plain, tiles = labelled(images, ["epoch 7"], best=0)
    _, unframed = labelled(images, ["epoch 7"], best=-1)

    gold, edge = logic._outline_widths(min(size))
    covered = gold + edge
    tall = tiles.shape[1]
    assert torch.equal(is_gold(tiles[0]), frame(tall, size[1], gold))
    inside = band_rows(tiles[0], plain, images)[:, covered:-covered]
    whole = band_rows(unframed[0], plain, images)

    def text_pixels(area):
        return area[(area - whole[-1, 0]).abs().amax(dim=-1) > 0.01]

    assert len(text_pixels(whole)) > 0
    assert torch.equal(text_pixels(inside), text_pixels(whole))
