"""Asks Civitai about a model file by its hash. Nothing else about it is sent."""

import http.client
import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

from ..model_downloader.base import USER_AGENT
from ..model_downloader.public_network import AddressNotPublicError, build_opener
from ..model_downloader.tokens import resolve_token
from ..model_settings.model_hashes import is_sha256

BY_HASH_URL = "https://civitai.com/api/v1/model-versions/by-hash/"
TIMEOUT = 15  # seconds, for each network operation
DEADLINE = 30  # seconds, for the whole answer
MAX_BYTES = 4 * 1024 * 1024
CHUNK_BYTES = 64 * 1024

RATE_LIMITED = "Civitai is limiting requests. Try again in a few minutes."
UNREACHABLE = "Civitai could not be reached. Try again later."
BAD_ANSWER = "Civitai sent an answer that could not be read."


class CivitaiError(Exception):
    """Civitai gave no answer; the message is for the user."""


def _status_message(status: int) -> str:
    if status == 429:
        return RATE_LIMITED
    if status in (401, 403):
        return f"Civitai refused the request (HTTP {status})."
    return UNREACHABLE if status >= 500 else BAD_ANSWER


def _read_body(response: Any, until: float) -> bytes:
    """The whole body, unless it is too long or takes too long."""
    body = b""
    while chunk := response.read1(CHUNK_BYTES):
        body += chunk
        if len(body) > MAX_BYTES:
            raise CivitaiError(BAD_ANSWER)
        if time.monotonic() > until:
            raise CivitaiError(UNREACHABLE)
    return body


def _parse(body: bytes, content_type: str) -> Dict[str, Any]:
    if content_type != "application/json":
        raise CivitaiError(BAD_ANSWER)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise CivitaiError(BAD_ANSWER) from None
    if not isinstance(data, dict):
        raise CivitaiError(BAD_ANSWER)
    return data


def _request(sha256: str) -> urllib.request.Request:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    token = resolve_token("civitai")
    if token:  # the opener drops it on a redirect to another host
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(BY_HASH_URL + sha256, headers=headers)


def fetch_by_hash(sha256: str) -> Optional[Dict[str, Any]]:
    """The model version a file belongs to, or None when Civitai does not know it.

    Raises:
        CivitaiError: If there is no usable answer.
    """
    if not is_sha256(sha256):
        raise ValueError("Not a SHA-256")
    until = time.monotonic() + DEADLINE
    try:
        with build_opener().open(_request(sha256), timeout=TIMEOUT) as response:
            body = _read_body(response, until)
            content_type = response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise CivitaiError(_status_message(error.code)) from None
    except (OSError, http.client.HTTPException, AddressNotPublicError):
        raise CivitaiError(UNREACHABLE) from None
    return _parse(body, content_type)
