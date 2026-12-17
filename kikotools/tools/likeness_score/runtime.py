"""What the node borrows from its host: optional packages and ComfyUI itself."""

import importlib
from contextlib import contextmanager
from typing import Any, Iterator

import torch

# Import name -> what to tell the user to install.
OPTIONAL_PACKAGES = {
    "cv2": "opencv-python-headless",
    "onnxruntime": "onnxruntime-gpu (or onnxruntime on a machine without an NVIDIA GPU)",
    "transformers": "transformers",
}


def require(module: str) -> Any:
    """Import an optional package, or fail with a message that names it."""
    try:
        return importlib.import_module(module)
    except ImportError as error:
        raise ImportError(
            f"Kiko Likeness Score needs the Python package '{module}', which could "
            f"not be loaded ({error}). Install {OPTIONAL_PACKAGES[module]} in "
            "ComfyUI's Python environment and restart ComfyUI."
        ) from error


def _model_management() -> Any:
    """ComfyUI's memory manager, or None outside ComfyUI."""
    try:
        import comfy.model_management
    except ImportError:
        return None
    return comfy.model_management


def check_interrupt() -> None:
    """Stop here if the user cancelled the run."""
    management = _model_management()
    if management is not None:
        management.throw_exception_if_processing_interrupted()


@contextmanager
def on_comfy_device(net: torch.nn.Module) -> Iterator[torch.device]:
    """Keep a CPU network on ComfyUI's device for the block, and no longer."""
    management = _model_management()
    if management is None:
        yield torch.device("cpu")
        return
    from comfy.model_patcher import ModelPatcher

    device = management.get_torch_device()
    patcher = ModelPatcher(net, load_device=device, offload_device=torch.device("cpu"))
    try:
        # Makes room by unloading other models when it has to.
        management.load_models_gpu([patcher])
        # In its low-memory modes ComfyUI leaves part of a model on the CPU, which
        # plain torch layers cannot run with.
        net.to(device)
        yield device
    finally:
        _unload(management, patcher)


def _unload(management: Any, patcher: Any) -> None:
    """Move the network back to the CPU and drop it from ComfyUI's model list."""
    loaded = management.current_loaded_models
    for index, entry in enumerate(loaded):
        if entry.model is patcher:
            del loaded[index]
            entry.model_unload()
            break
    else:
        patcher.detach()
    management.soft_empty_cache()
