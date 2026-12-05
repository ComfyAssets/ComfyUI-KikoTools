"""Unit tests for Kiko String To Combo, with parity against logicutils."""

import pytest


def oracle(string, separator, index=0):
    """Verbatim body of the logicutils StringToCombo conversion."""
    if isinstance(string, (float, int, bool)):
        return string
    if separator == "" or separator == None or separator not in string:  # noqa: E711
        return string
    splitted = string.split(separator)
    if index >= len(splitted):
        return splitted[-1]
    return splitted[index]


PARITY_CASES = [
    ("euler", "$", 0),
    ("a$b$c", "$", 0),
    ("a$b$c", "$", 2),
    ("a$b$c", "$", 7),
    ("a$b$c", "$", -1),
    ("a$b$c", "$", -3),
    ("a$$c", "$", 1),
    ("$", "$", 0),
    ("a,b", "", 1),
    ("a,b", None, 1),
    ("a,b", "$", 1),
    (1.5, "$", 0),
    (3, "$", 0),
    (True, "$", 0),
    ("", "$", 0),
    ("a::b", "::", 1),
]


class TestPick:
    @pytest.mark.parametrize("args", PARITY_CASES)
    def test_matches_logicutils(self, args):
        from kikotools.tools.string_to_combo.logic import pick

        expected = oracle(*args)
        actual = pick(*args)

        assert actual == expected
        assert type(actual) is type(expected)

    def test_negative_index_beyond_start_raises_like_logicutils(self):
        from kikotools.tools.string_to_combo.logic import pick

        with pytest.raises(IndexError):
            oracle("a$b$c", "$", -5)
        with pytest.raises(IndexError):
            pick("a$b$c", "$", -5)


class TestKikoStringToComboNode:
    def test_convert_returns_one_tuple(self):
        from kikotools.tools.string_to_combo.node import KikoStringToComboNode

        assert KikoStringToComboNode().convert("a$b$c", "$", 1) == ("b",)

    def test_convert_index_defaults_to_zero(self):
        from kikotools.tools.string_to_combo.node import KikoStringToComboNode

        assert KikoStringToComboNode().convert("a$b", "$") == ("a",)

    def test_input_types(self):
        from kikotools.tools.string_to_combo.node import KikoStringToComboNode

        types = KikoStringToComboNode.INPUT_TYPES()

        assert types["required"]["string"] == ("STRING", {"default": ""})
        assert types["required"]["separator"][0] == "STRING"
        assert types["required"]["separator"][1]["default"] == "$"
        index_type, index_opts = types["optional"]["index"]
        assert index_type == "INT"
        assert index_opts["default"] == 0
        assert "min" not in index_opts and "max" not in index_opts

    def test_output_is_wildcard(self):
        from kikotools.base.any_type import AnyType
        from kikotools.tools.string_to_combo.node import KikoStringToComboNode

        assert len(KikoStringToComboNode.RETURN_TYPES) == 1
        assert isinstance(KikoStringToComboNode.RETURN_TYPES[0], AnyType)
        assert KikoStringToComboNode.RETURN_TYPES[0] == "*"
        assert not KikoStringToComboNode.RETURN_TYPES[0] != "COMBO"
        assert KikoStringToComboNode.RETURN_NAMES == ("value",)
        assert KikoStringToComboNode.FUNCTION == "convert"
        assert KikoStringToComboNode.CATEGORY == "🫶 ComfyAssets/🛠️ Utils"

    def test_registered(self):
        import kikotools

        assert "KikoStringToCombo" in kikotools.NODE_CLASS_MAPPINGS
        assert (
            kikotools.NODE_DISPLAY_NAME_MAPPINGS["KikoStringToCombo"]
            == "Kiko String To Combo"
        )
