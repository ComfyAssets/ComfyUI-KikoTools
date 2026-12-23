from kikotools.tools.model_resolution_picker.families import (
    CHIPS,
    DEFAULT_FAMILY,
    FAMILIES,
    MIRROR,
    families_payload,
    family_labels,
    resolve_family,
)
from kikotools.tools.model_resolution_picker.logic import generate_size

CHIP_RATIO = {c: int(c.split(":")[0]) / int(c.split(":")[1]) for c in CHIPS}


def test_chip_order_and_mirrors():
    assert CHIPS == (
        "1:1",
        "4:5",
        "5:4",
        "3:4",
        "4:3",
        "2:3",
        "3:2",
        "9:16",
        "16:9",
        "21:9",
        "9:21",
    )
    assert all(MIRROR[MIRROR[c]] == c for c in CHIPS)


def test_every_size_is_on_step_and_within_seven_percent_of_its_chip():
    for family in FAMILIES:
        for chip, entries in family.sizes.items():
            for w, h in entries:
                assert w % family.step == 0 and h % family.step == 0, (
                    family.label,
                    w,
                    h,
                )
                assert abs(w / h - CHIP_RATIO[chip]) / CHIP_RATIO[chip] <= 0.07, (
                    family.label,
                    chip,
                    w,
                    h,
                )


def test_every_entry_has_its_mirror_and_lists_are_sorted():
    for family in FAMILIES:
        for chip, entries in family.sizes.items():
            assert list(entries) == sorted(entries, key=lambda s: s[0] * s[1])
            for w, h in entries:
                assert (h, w) in family.sizes.get(MIRROR[chip], ()), (
                    family.label,
                    chip,
                    w,
                    h,
                )


def test_defaults_labels_and_must_includes():
    labels = family_labels()
    assert labels[0] == "SD 1.5" and "SDXL" in labels and DEFAULT_FAMILY == "SDXL"
    assert len(set(labels)) == len(labels)
    for family in FAMILIES:
        assert any(
            family.default in entries for entries in family.sizes.values()
        ), family.label
    flux2 = [(1248, 832), (832, 1248), (2048, 2048), (1920, 1088), (1088, 1920)]
    must = {
        "SDXL": [(1344, 768)],
        "Flux.1": [(1920, 1088), (1088, 1920)],
        "Flux.2 / Klein / MOSS": flux2,
        "Flux.3 Klein": [(768, 768), (832, 1248), (1536, 1536), (2048, 2048)],
        "HiDream O1": [(2048, 2048), (2560, 1440), (1312, 3104)],
        "Krea 2": [(1024, 1024), (2048, 2048), (1024, 1536), (1536, 1024)],
        "Z-Image": [(1680, 720), (1280, 1280)],
        "Qwen-Image": [(1664, 928)],
        "Qwen-Image 2.1": [(2048, 2048), (2400, 1792), (2528, 1696), (2752, 1536)],
        "HunyuanImage 2.1": [(2560, 1536), (2304, 1792)],
        "MiniMax H3 Image": [(2048, 2048), (1376, 768), (5472, 3072), (6272, 2688)],
        "Illustrious XL": [(1248, 1824), (1536, 1536), (1152, 2048)],
        "Wan 2.2 (keyframes)": [(1280, 704), (640, 640), (960, 960)],
        "LTX-2 (keyframes)": [(960, 544), (768, 512)],
        "HunyuanVideo 1.5 (keyframes)": [(848, 480)],
        "MiniMax H3 (keyframes)": [(864, 480)],
        "SD 1.5": [(512, 512), (768, 768), (512, 768), (768, 512)],
    }
    for label, required in must.items():
        listed = {
            size for entries in resolve_family(label).sizes.values() for size in entries
        }
        for size in required:
            assert size in listed, (label, size)


def test_no_size_is_listed_under_two_chips():
    for family in FAMILIES:
        seen = {}
        for chip, entries in family.sizes.items():
            for size in entries:
                assert size not in seen, (family.label, size, seen[size], chip)
                seen[size] = chip


def test_resolve_family_by_alias_and_unknown():
    assert resolve_family("SDXL").step == 64
    assert resolve_family("nope") is None


def test_payload_is_json_shaped():
    payload = families_payload()
    assert payload["default"] == "SDXL" and payload["chips"] == list(CHIPS)
    sdxl = next(f for f in payload["families"] if f["label"] == "SDXL")
    assert (
        sdxl["sizes"]["3:2"] == [[1216, 832]]
        and sdxl["vaeRatio"] == 8
        and sdxl["group"] == "image"
    )


H3_IMAGE = {
    "1:1": [(1024, 1024), (2048, 2048), (4096, 4096)],
    "5:4": [(1152, 928), (2304, 1824), (4576, 3648)],
    "4:3": [(1184, 896), (2368, 1760), (4736, 3552)],
    "3:2": [(1248, 832), (2496, 1664), (5024, 3360)],
    "16:9": [(1376, 768), (2720, 1536), (5472, 3072)],
    "21:9": [(1568, 672), (3136, 1344), (6272, 2688)],
}


def test_minimax_h3_image_ships_the_reference_table():
    family = resolve_family("MiniMax H3 Image")
    assert (family.group, family.vae_ratio, family.step) == ("image", 16, 32)
    assert tuple(family.megapixels) == (1.0, 4.0, 16.0)
    assert tuple(family.default) == (2048, 2048)
    expected = dict(H3_IMAGE)
    for chip, sizes in H3_IMAGE.items():
        expected[MIRROR[chip]] = [(h, w) for w, h in sizes]
    assert {c: [tuple(s) for s in e] for c, e in family.sizes.items()} == expected


def test_minimax_h3_image_sits_after_hunyuan_image():
    labels = family_labels()
    assert labels.index("MiniMax H3 Image") == labels.index("HunyuanImage 2.1") + 1


def test_flux3_klein_ships_the_official_tiers():
    family = resolve_family("Flux.3 Klein")
    assert (family.group, family.vae_ratio, family.step) == ("image", 16, 16)
    assert family.megapixels == (0.5625, 1.0, 2.25, 4.0, 16.0)
    assert family.default == (1024, 1024)
    for chip, entries in family.sizes.items():
        ratio = tuple(int(side) for side in chip.split(":"))
        assert list(entries) == [
            generate_size(*ratio, tier, family.step) for tier in family.megapixels
        ], chip


def test_flux3_klein_has_its_own_family():
    labels = family_labels()
    flux2 = resolve_family("Flux.2 / Klein / MOSS")
    assert labels.index("Flux.3 Klein") == labels.index(flux2.label) + 1
    assert "Flux.3" not in flux2.models
    assert resolve_family("FLUX 3 Klein").label == "Flux.3 Klein"


HIDREAM_O1 = {
    "1:1": [(2048, 2048)],
    "5:4": [(2304, 1792)],
    "4:3": [(2304, 1728)],
    "3:2": [(2496, 1664)],
    "16:9": [(2560, 1440)],
    "21:9": [(3104, 1312)],
}


def test_hidream_o1_ships_only_the_trained_sizes():
    family = resolve_family("HiDream O1")
    assert (family.group, family.vae_ratio, family.step) == ("image", 1, 32)
    assert family.megapixels == (4.0,)
    assert family.default == (2048, 2048)
    expected = dict(HIDREAM_O1)
    for chip, sizes in HIDREAM_O1.items():
        expected[MIRROR[chip]] = [(h, w) for w, h in sizes]
    assert {c: list(e) for c, e in family.sizes.items()} == expected
