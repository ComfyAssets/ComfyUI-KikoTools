"""Server route that looks up the suggested settings of one model."""

import asyncio
import logging
from typing import Any

from aiohttp import web

from ...base.request_guard import read_json_post
from .hashing import HashFailedError
from .service import ModelNotFoundError, look_up

logger = logging.getLogger(__name__)

MAX_NAME_LENGTH = 4096


def _refuse(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def lookup_route(request: Any) -> web.Response:
    """Answer with the settings, or with how far the hash of the file is."""
    body, refusal = await read_json_post(request)
    if refusal:
        return _refuse(*refusal)
    model, recheck = body.get("model"), body.get("recheck", False)
    if not isinstance(model, str) or not 0 < len(model) <= MAX_NAME_LENGTH:
        return _refuse(400, "model is required")
    if not isinstance(recheck, bool):
        return _refuse(400, "recheck is true or false")
    try:
        answer = await asyncio.to_thread(look_up, model, recheck)
    except ModelNotFoundError as error:
        return _refuse(404, str(error))
    except HashFailedError as error:
        return _refuse(409, str(error))
    except Exception:  # noqa: BLE001 - its text could name folders of the server
        logger.exception("[KikoTools] Model lookup failed")
        return _refuse(500, "The lookup failed. The ComfyUI log says why.")
    return web.json_response(answer)
