"""Kiko Model Hint node for ComfyUI."""

from typing import Any, Dict, Tuple

from ...base.base_node import ComfyAssetsBaseNode


class KikoModelHintNode(ComfyAssetsBaseNode):
    """
    Suggested steps, CFG, sampler and scheduler for the models of a workflow.

    Everything happens in the browser and in the lookup route, on a click. The
    browser leaves the node out of the queued prompt, so it never runs.
    """

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        """Define the input types for the ComfyUI node."""
        return {"required": {}}

    RETURN_TYPES: Tuple[str, ...] = ()
    FUNCTION = "do_nothing"
    CATEGORY = "🫶 ComfyAssets/🌀 Samplers"
    DESCRIPTION = (
        "Reads the open workflow, looks up the suggested steps, CFG, sampler and "
        "scheduler of each model, and writes them into its KSampler when you click "
        "Apply. Only a model file's hash is sent to Civitai, and only on a click."
    )

    def do_nothing(self) -> Tuple[()]:
        return ()


# Setup API routes
try:
    import server

    from .routes import lookup_route

    server.PromptServer.instance.routes.post("/kikotools/model_hint/lookup")(
        lookup_route
    )
except ImportError:
    # Server not available during testing
    pass
