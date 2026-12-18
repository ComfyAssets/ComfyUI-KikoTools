"""Character Hint nodes: dropdowns in, one plain-text hint out."""

import hashlib
import json
from typing import Any, Dict, Optional, Tuple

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
    ) -> str:
        """
        The hint text itself, so an edited options file reruns the node.

        ComfyUI passes None for a linked input; ancestry reruns the node when
        that value changes, so the stamp only has to follow the options file.
        An unknown age is written as a fixed placeholder. An unknown trait
        could pick any phrase, so a digest of every table stands in for it.
        """
        tables = options.tables()
        known = {name: UNSET if v is None else v for name, v in values.items()}
        try:
            stamp = logic.build_hint(
                cls.GENDER,
                DEFAULT_AGE if age is None else age,
                known,
                extra,
                tables,
            )
        except ValueError as exc:
            stamp = f"error: {exc}"
        if age is None:
            stamp = f"age linked; {stamp}"
        if None in values.values():
            stamp = f"{stamp}\ntables {_digest(tables)}"
        return stamp

    def build(self, age: int, extra: str = "", **values: str) -> Tuple[str]:
        return (logic.build_hint(self.GENDER, age, values, extra, options.tables()),)


def _digest(tables: Any) -> str:
    text = json.dumps(tables, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class CharacterHintFemaleNode(_CharacterHintNode):
    GENDER = logic.FEMALE


class CharacterHintMaleNode(_CharacterHintNode):
    GENDER = logic.MALE
