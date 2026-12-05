"""Pure logic for saving and loading latents as safetensors files."""

import contextlib
import os
import secrets
import stat
import tempfile
from typing import Any, Dict, List

import safetensors.torch
import torch
from safetensors.torch import load_file

from ...base.model_folders import natural_sort

SORT_CHOICES = ("date", "name")
EXTENSION = ".safetensors"
TEMP_DIR_PREFIX = ".kiko-"
TEMP_NAME = "latent" + EXTENSION
PROBE_NAME = "mode-probe"


def resolve_folder(folder: str, output_dir: str) -> str:
    """Resolve folder against the output dir and require it to stay inside.

    Both sides are compared as real paths so a symlinked output directory
    works and a symlink inside it that points elsewhere is rejected.
    """
    folder = folder.strip()
    if not folder:
        raise ValueError("Latent folder is empty")

    real_output = os.path.realpath(output_dir)
    real_folder = os.path.realpath(os.path.join(real_output, folder))
    try:
        inside = os.path.commonpath([real_output, real_folder]) == real_output
    except ValueError:
        inside = False
    if not inside:
        raise ValueError(
            f"Latent folder '{folder}' must be inside ComfyUI's output folder"
        )
    return real_folder


def _reject_path_like(value: str, label: str) -> None:
    """Raise ValueError when value could point outside the target folder."""
    separators = {"/", "\\", os.sep}
    if os.altsep:
        separators.add(os.altsep)
    if any(sep in value for sep in separators) or value == ".." or os.path.isabs(value):
        raise ValueError(
            f"Latent {label} '{value}' must be a plain name without path parts"
        )


def latent_filename(filename: str, suffix: str) -> str:
    """Build the safetensors file name, using a random name when empty."""
    filename = filename.strip()
    suffix = suffix.strip()
    _reject_path_like(filename, "filename")
    _reject_path_like(suffix, "suffix")
    if not filename:
        filename = f"latent_{secrets.token_hex(8)}"
    return f"{filename}{suffix}{EXTENSION}"


def _default_file_mode(private_dir: str) -> int:
    """Return the permissions an ordinary new file gets in private_dir."""
    # Asking with a probe file leaves the umask alone: it is shared by every
    # thread in the server, so changing it even briefly affects their files.
    probe = os.path.join(private_dir, PROBE_NAME)
    fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        os.close(fd)
        return stat.S_IMODE(os.stat(probe).st_mode)
    finally:
        with contextlib.suppress(OSError):
            os.remove(probe)


def _write_atomically(tensors: Dict[str, torch.Tensor], final_path: str) -> None:
    """Stream tensors into a private temp dir beside final_path, then rename."""
    # mkdtemp creates a new 0700 directory under a short unique name, so nothing
    # can be planted at the temp path and long file names still fit.
    temp_dir = tempfile.mkdtemp(dir=os.path.dirname(final_path), prefix=TEMP_DIR_PREFIX)
    temp_path = os.path.join(temp_dir, TEMP_NAME)
    try:
        safetensors.torch.save_file(tensors, temp_path)
        os.chmod(temp_path, _default_file_mode(temp_dir))
        os.replace(temp_path, final_path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(temp_path)
        with contextlib.suppress(OSError):
            os.rmdir(temp_dir)


def save_latent(latent: Dict[str, Any], folder: str, name: str) -> str:
    """Write the latent atomically (temp file, then rename) and return its path."""
    if "samples" not in latent:
        raise ValueError("Latent has no 'samples' tensor to save")

    tensors = {"latent": latent["samples"].contiguous()}
    if latent.get("noise_mask") is not None:
        tensors["noise_mask"] = latent["noise_mask"].contiguous()
    if latent.get("batch_index") is not None:
        tensors["batch_index"] = torch.tensor(
            list(latent["batch_index"]), dtype=torch.int64
        )

    final_path = os.path.join(folder, name)
    if os.path.dirname(os.path.realpath(final_path)) != os.path.realpath(folder):
        raise ValueError(f"Latent file name '{name}' must stay inside {folder}")

    os.makedirs(folder, exist_ok=True)
    _write_atomically(tensors, final_path)
    return final_path


def _is_regular_file(path: str) -> bool:
    """True for a regular file that is not a symlink."""
    return not os.path.islink(path) and os.path.isfile(path)


def latent_files(folder: str, sort_by: str, oldest_first: bool) -> List[str]:
    """List *.safetensors files directly in folder, newest or naturally sorted."""
    if sort_by not in SORT_CHOICES:
        raise ValueError(f"Unknown sort_by '{sort_by}', expected one of {SORT_CHOICES}")
    if not os.path.isdir(folder):
        raise FileNotFoundError(f"Latent folder not found: {folder}")

    paths = [
        os.path.join(folder, entry)
        for entry in os.listdir(folder)
        if entry.endswith(EXTENSION) and _is_regular_file(os.path.join(folder, entry))
    ]
    if not paths:
        raise FileNotFoundError(f"No {EXTENSION} latent files in {folder}")

    by_base = {os.path.basename(p): p for p in paths}
    ordered = [by_base[n] for n in natural_sort(list(by_base))]
    if sort_by == "date":
        # Stable sort keeps natural name order among equal timestamps.
        ordered.sort(key=lambda p: os.stat(p).st_mtime_ns, reverse=True)
    if oldest_first:
        ordered.reverse()
    return ordered


def load_latent(path: str) -> Dict[str, Any]:
    """Load a latent file written by save_latent (or crt-nodes)."""
    try:
        tensors = load_file(path)
    except Exception as exc:
        raise ValueError(f"Cannot read latent file {path}: {exc}") from exc
    if "latent" not in tensors:
        raise ValueError(f"Not a latent file (no 'latent' tensor): {path}")

    result: Dict[str, Any] = {"samples": tensors["latent"]}
    if "noise_mask" in tensors:
        result["noise_mask"] = tensors["noise_mask"]
    if "batch_index" in tensors:
        result["batch_index"] = [int(i) for i in tensors["batch_index"].tolist()]
    return result
