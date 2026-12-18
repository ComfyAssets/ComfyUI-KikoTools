"""Server route that copies a shipped system prompt into the user folder."""

import shutil
from pathlib import Path
from typing import Any

from aiohttp import web

from ...base.request_guard import read_json_post
from .library import OVERRIDE_DIR, OVERRIDE_SUBDIR, SHIPPED_DIR, override_dir

# Where the copy is, as the browser is told: the full path stays on the server.
SHOWN_DIR = f"ComfyUI/user/{OVERRIDE_DIR}/{OVERRIDE_SUBDIR}"


def copy_to_user(stem: str) -> Path:
    """Copy the shipped prompt named ``stem`` into the override folder."""
    source = next((p for p in SHIPPED_DIR.glob("*.md") if p.stem == stem), None)
    if source is None:
        raise ValueError(f"Unknown base model '{stem}'")
    target_dir = override_dir()
    if target_dir is None:
        raise RuntimeError("No ComfyUI user directory available")
    target = target_dir / source.name
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "xb") as out, open(source, "rb") as src:
            shutil.copyfileobj(src, out)
    except FileExistsError:
        raise FileExistsError(str(target)) from None
    return target


async def copy_route(request: Any) -> web.Response:
    body, refusal = await read_json_post(request)
    if refusal:
        return web.json_response({"error": refusal[1]}, status=refusal[0])
    stem = body.get("base_model")
    if not isinstance(stem, str):
        return web.json_response({"error": "base_model is required"}, status=400)
    try:
        target = copy_to_user(stem)
    except ValueError as error:
        return web.json_response({"error": str(error)}, status=400)
    except FileExistsError:
        return web.json_response(
            {"error": "already exists", "path": f"{SHOWN_DIR}/{stem}.md"}, status=409
        )
    except RuntimeError as error:
        return web.json_response({"error": str(error)}, status=500)
    return web.json_response({"path": f"{SHOWN_DIR}/{target.name}"})
