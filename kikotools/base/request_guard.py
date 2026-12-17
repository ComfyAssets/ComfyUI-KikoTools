"""Checks on a POST before its body is used.

They keep other web pages from posting through somebody's browser. They do not decide
what a request may reach (a client that is not a browser can send any header): that is
what ``allowed_folders`` is for. The origin check is adapted from ComfyUI-PromptManager
(MIT, ComfyAssets).
"""

from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import urlsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
JSON_TYPE = "application/json"
NOT_OUR_PAGE = (
    "The request did not come from this ComfyUI's own page. If you use ComfyUI through "
    "a reverse proxy, let it pass on the Host header or send X-Forwarded-Host."
)

Refusal = Tuple[int, str]


def _host_and_port(authority: str) -> Optional[Tuple[str, Optional[int]]]:
    """(host, port) of a Host header, or None when it does not parse."""
    try:
        parts = urlsplit(f"//{authority}")
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    return (host.rstrip("."), port) if host else None


def _first_value(headers: Mapping[str, str], name: str) -> Optional[str]:
    """The client's entry of a comma-separated forwarding header, if there is one."""
    value = headers.get(name)
    return (value.split(",")[0].strip() or None) if value else None


def _origin_parts(origin: str) -> Optional[Tuple[str, str, int]]:
    """(scheme, host, port) of an Origin header, or None when it is not a plain one."""
    try:
        parts = urlsplit(origin)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    default = DEFAULT_PORTS.get(parts.scheme)
    extra = parts.username or parts.password or parts.path or parts.query
    if default is None or not host or extra or parts.fragment:
        return None
    return parts.scheme, host.rstrip("."), port or default


def is_same_origin_request(headers: Mapping[str, str]) -> bool:
    """Whether the page that sent the request came from this server.

    Compares the host and port in Origin with X-Forwarded-Host or Host.
    Sec-Fetch-Site must agree when it is sent.

    The scheme is left out on purpose. Behind two proxies the inner one reports http
    for a page that the browser got over https. Nothing is lost against other pages:
    they have another host or port. The http page of the same host is told apart by
    Sec-Fetch-Site, which browsers send to every https address.
    """
    origin = _origin_parts(headers.get("Origin") or "")
    if origin is None:
        return False
    if headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        return False
    authority = _first_value(headers, "X-Forwarded-Host") or headers.get("Host", "")
    host = _host_and_port(authority)
    if host is None:
        return False
    scheme, origin_host, origin_port = origin
    return (origin_host, origin_port) == (host[0], host[1] or DEFAULT_PORTS[scheme])


async def read_json_post(
    request: Any,
) -> Tuple[Dict[str, Any], Optional[Refusal]]:
    """(body, None), or ({}, (status, message)) for a POST that is not accepted."""
    if request.content_type != JSON_TYPE:
        return {}, (415, "Send the request as application/json.")
    if not is_same_origin_request(request.headers):
        return {}, (403, NOT_OUR_PAGE)
    try:
        data = await request.json()
    except ValueError:  # bad JSON or bad text encoding
        return {}, (400, "Invalid JSON.")
    if not isinstance(data, dict):
        return {}, (400, "Invalid payload.")
    return data, None
