"""Unit tests for KikoBooleanInvertNode."""

import pytest


def _node():
    from kikotools.tools.boolean_invert.node import KikoBooleanInvertNode

    return KikoBooleanInvertNode()


class TestKikoBooleanInvertNode:
    @pytest.mark.parametrize("value, expected", [(True, False), (False, True)])
    def test_invert_flips_value(self, value, expected):
        assert _node().invert(value) == (expected,)

    def test_single_boolean_in_and_out_so_bypass_passes_through(self):
        from kikotools.tools.boolean_invert.node import KikoBooleanInvertNode

        required = KikoBooleanInvertNode.INPUT_TYPES()["required"]
        assert required == {"value": ("BOOLEAN", {"default": True})}
        assert KikoBooleanInvertNode.RETURN_TYPES == ("BOOLEAN",)
        assert KikoBooleanInvertNode.RETURN_NAMES == ("value",)
        assert KikoBooleanInvertNode.FUNCTION == "invert"

    def test_no_cache_or_validation_hooks(self):
        from kikotools.tools.boolean_invert.node import KikoBooleanInvertNode

        assert not hasattr(KikoBooleanInvertNode, "IS_CHANGED")
        assert not hasattr(KikoBooleanInvertNode, "VALIDATE_INPUTS")

    def test_category(self):
        from kikotools.tools.boolean_invert.node import KikoBooleanInvertNode

        assert KikoBooleanInvertNode.CATEGORY == "🫶 ComfyAssets/🛠️ Utils"

    def test_registered(self):
        import kikotools

        assert "KikoBooleanInvert" in kikotools.NODE_CLASS_MAPPINGS
        assert (
            kikotools.NODE_DISPLAY_NAME_MAPPINGS["KikoBooleanInvert"]
            == "Kiko Boolean Invert"
        )
