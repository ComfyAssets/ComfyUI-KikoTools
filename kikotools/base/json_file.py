"""Small JSON files in the user folder, replaced whole or not at all."""

import json
import logging
import os
import tempfile
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

USER_SUBFOLDER = "kikotools"


def user_file(*names: str) -> Optional[str]:
    """A path below ComfyUI's user folder for KikoTools, or None outside ComfyUI."""
    try:
        import folder_paths

        folder = folder_paths.get_user_directory()
    except (ImportError, AttributeError):
        return None
    if not isinstance(folder, str) or not folder:
        return None
    return os.path.join(folder, USER_SUBFOLDER, *names)


def read_json(path: str) -> Optional[Dict[str, Any]]:
    """The object in a JSON file, or None when there is none that can be read."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path: str, data: Dict[str, Any]) -> bool:
    """Replace a JSON file in one step. False, and a log line, when that fails."""
    folder = os.path.dirname(path)
    temporary = None
    try:
        os.makedirs(folder, exist_ok=True)
        handle, temporary = tempfile.mkstemp(suffix=".tmp", dir=folder)
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(temporary, path)
        return True
    except OSError as error:
        logger.warning("[KikoTools] Could not write %s: %s", path, error)
        if temporary:
            _remove(temporary)
        return False


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        logger.debug("[KikoTools] Could not remove %s", path)
