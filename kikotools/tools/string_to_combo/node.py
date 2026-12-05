"""Kiko String To Combo node."""

from typing import Any, Tuple

from ...base import ComfyAssetsBaseNode
from ...base.any_type import AnyType
from .logic import pick

ANY_TYPE = AnyType("*")


class KikoStringToComboNode(ComfyAssetsBaseNode):
    """Pick one part of a separated string and output it as a wildcard value.

    The wildcard output lets the result connect to a combo widget input.
    """

    CATEGORY = "🫶 ComfyAssets/🛠️ Utils"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "string": ("STRING", {"default": ""}),
                "separator": ("STRING", {"default": "$"}),
            },
            "optional": {
                "index": ("INT", {"default": 0}),
            },
        }

    RETURN_TYPES = (ANY_TYPE,)
    RETURN_NAMES = ("value",)
    FUNCTION = "convert"

    def convert(self, string: Any, separator: str, index: int = 0) -> Tuple[Any]:
        """Return the selected part of the string."""
        return (pick(string, separator, index),)
