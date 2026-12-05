"""Kiko Save Latent To Folder and Kiko Load Latest Latent nodes."""

import os
from typing import Any, Dict, Tuple

from ...base import ComfyAssetsBaseNode
from .logic import (
    SORT_CHOICES,
    latent_filename,
    latent_files,
    load_latent,
    resolve_folder,
    save_latent,
)

LATENTS_CATEGORY = "🫶 ComfyAssets/📦 Latents"


def _output_dir() -> str:
    import folder_paths

    return folder_paths.get_output_directory()


class KikoSaveLatentToFolderNode(ComfyAssetsBaseNode):
    """Save a latent as a safetensors file in a folder inside the output dir."""

    CATEGORY = LATENTS_CATEGORY

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "latent": ("LATENT",),
                "folder": ("STRING", {"default": ""}),
                "filename": ("STRING", {"default": "latent"}),
                "suffix": ("STRING", {"default": ""}),
            }
        }

    RETURN_TYPES = ("LATENT",)
    RETURN_NAMES = ("latent",)
    FUNCTION = "save"
    OUTPUT_NODE = True

    def save(
        self, latent: Dict[str, Any], folder: str, filename: str, suffix: str
    ) -> Tuple[Dict[str, Any]]:
        """Write the latent to disk and pass it through unchanged."""
        target = resolve_folder(folder, _output_dir())
        save_latent(latent, target, latent_filename(filename, suffix))
        return (latent,)


class KikoLoadLatestLatentNode(ComfyAssetsBaseNode):
    """Load the newest (or first by name) latent file from a folder."""

    CATEGORY = LATENTS_CATEGORY

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "folder": ("STRING", {"default": ""}),
                "sort_by": (list(SORT_CHOICES), {"default": "date"}),
                "oldest_first": ("BOOLEAN", {"default": False}),
            }
        }

    RETURN_TYPES = ("LATENT",)
    RETURN_NAMES = ("latent",)
    FUNCTION = "load"

    @classmethod
    def IS_CHANGED(cls, folder: str, sort_by: str, oldest_first: bool) -> str:
        """Re-run when the selected file changes; never raise."""
        try:
            target = resolve_folder(folder, _output_dir())
            path = latent_files(target, sort_by, oldest_first)[0]
            return f"{path}:{os.stat(path).st_mtime_ns}"
        except Exception as exc:  # noqa: BLE001 - IS_CHANGED must not raise
            return f"error: {exc}"

    def load(
        self, folder: str, sort_by: str, oldest_first: bool
    ) -> Tuple[Dict[str, Any]]:
        """Load the first latent file in the chosen order."""
        target = resolve_folder(folder, _output_dir())
        path = latent_files(target, sort_by, oldest_first)[0]
        return (load_latent(path),)
