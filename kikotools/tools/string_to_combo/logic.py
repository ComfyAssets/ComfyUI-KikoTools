"""Core logic for Kiko String To Combo."""

from typing import Any, Optional


def pick(string: Any, separator: Optional[str], index: int = 0) -> Any:
    """Return one part of ``string`` split on ``separator``.

    Mirrors the logicutils StringToCombo behaviour: numbers and booleans pass
    through, a missing or absent separator returns the string unchanged, an
    index past the end returns the last part, and a negative index uses Python
    list indexing (so one beyond the start raises IndexError).
    """
    if isinstance(string, (float, int, bool)):
        return string
    if not separator or separator not in string:
        return string
    parts = string.split(separator)
    if index >= len(parts):
        return parts[-1]
    return parts[index]
