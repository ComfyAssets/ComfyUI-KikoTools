"""Character Hint nodes: dropdowns in, one plain-text hint out."""

from typing import Any, Dict, Optional, Tuple, Union

from ...base.base_node import ComfyAssetsBaseNode
from . import logic, options
from .options import DEFAULT_AGE, MAX_AGE, MIN_AGE, UNSET


class _CharacterHintNode(ComfyAssetsBaseNode):
    """Shared behaviour; subclasses set GENDER."""

    GENDER = ""
    CATEGORY = "🫶 ComfyAssets/🧠 Prompts"
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("hint",)
    FUNCTION = "build"

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        required: Dict[str, Any] = {
            "age": (
                "INT",
                {
                    "default": DEFAULT_AGE,
                    "min": MIN_AGE,
                    "max": MAX_AGE,
                    "step": 1,
                    "display": "slider",
                },
            )
        }
        for name, labels in logic.fields(cls.GENDER, options.tables()).items():
            required[name] = ([UNSET, *labels], {"default": UNSET})
        return {
            "required": required,
            "optional": {
                "extra": (
                    "STRING",
                    {"multiline": True, "default": "", "tooltip": "Free text"},
                )
            },
        }

    @classmethod
    def IS_CHANGED(
        cls, age: Optional[int], extra: str = "", **values: Optional[str]
    ) -> Union[str, float]:
        """
        The hint text itself, so an edited options file reruns the node.

        ComfyUI passes None for a linked input; the phrase it picks is unknown
        until the run, so that gives NaN and the node always runs.
        """
        if age is None or None in values.values():
            return float("nan")
        try:
            return logic.build_hint(cls.GENDER, age, values, extra, options.tables())
        except ValueError as exc:
            return f"error: {exc}"

    def build(self, age: int, extra: str = "", **values: str) -> Tuple[str]:
        return (logic.build_hint(self.GENDER, age, values, extra, options.tables()),)


class CharacterHintFemaleNode(_CharacterHintNode):
    GENDER = logic.FEMALE


class CharacterHintMaleNode(_CharacterHintNode):
    GENDER = logic.MALE
