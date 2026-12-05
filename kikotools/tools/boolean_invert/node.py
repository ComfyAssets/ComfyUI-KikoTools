"""Kiko Boolean Invert node."""

from typing import Tuple

from ...base import ComfyAssetsBaseNode


class KikoBooleanInvertNode(ComfyAssetsBaseNode):
    """Return the logical negation of a BOOLEAN input.

    Keeps exactly one BOOLEAN input and one BOOLEAN output so that bypassing
    the node (mode 4) passes the input straight through.
    """

    CATEGORY = "🫶 ComfyAssets/🛠️ Utils"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"value": ("BOOLEAN", {"default": True})}}

    RETURN_TYPES = ("BOOLEAN",)
    RETURN_NAMES = ("value",)
    FUNCTION = "invert"

    def invert(self, value: bool) -> Tuple[bool]:
        """Return the negated value."""
        return (not value,)
