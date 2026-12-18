"""HTTP connections that only go to public internet addresses.

A download address comes from a workflow, so it may not choose a machine on the
server's own network. The host is looked up once, every address it has must be public,
and the connection goes to the addresses that were checked. This happens on every
connection, so each redirect is checked as well.
"""

import http.client
import ipaddress
import re
import socket
import ssl
import urllib.error
import urllib.request
from typing import Any, List, Optional, Tuple, Union
from urllib.parse import urlsplit

ALLOWED_SCHEMES = ("http", "https")
REFUSED = (
    "This address cannot be used. Downloads only work from a public internet address."
)
IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]
# (family, type, protocol, socket address), as getaddrinfo gives them
Endpoint = Tuple[int, int, int, Tuple[Any, ...]]

_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
# DNS tools in "fake IP" mode answer every name with an address from this range, and
# send a connection to it on to the real site.
_PLACEHOLDERS = ipaddress.IPv4Network("198.18.0.0/15")
# Behind a proxy this machine often cannot look up public names. Then only these are
# left to the proxy: the sites the downloaders support and the storage they redirect to.
_KNOWN_PUBLIC = (
    "civitai.com",
    "civitai.green",
    "civitai.red",
    "r2.cloudflarestorage.com",
    "huggingface.co",
    "hf.co",
)
_PLAIN_HOST = re.compile(r"^([A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]+)?$")
# A host whose last part is a number is an IPv4 address in some spelling.
_NUMERIC_HOST = re.compile(r"(^|\.)([0-9]+|0x[0-9a-f]*)\.?$")
_PROXIED = "_kiko_proxied"


class AddressNotPublicError(ValueError):
    """The one answer for every refused host. It does not say what is there."""

    def __init__(self) -> None:
        super().__init__(REFUSED)


def _carried_ipv4(address: IPAddress) -> Optional[ipaddress.IPv4Address]:
    """The IPv4 address inside an IPv6 address that stands for one, if any."""
    if isinstance(address, ipaddress.IPv4Address):
        return None
    if address in _NAT64:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address.ipv4_mapped or address.sixtofour


def is_public_address(text: str) -> bool:
    """Whether an address is one anybody on the internet could reach."""
    try:
        address: IPAddress = ipaddress.ip_address(text)
    except ValueError:  # an IPv6 zone on old Pythons, or not an address
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if getattr(address, "scope_id", None) or address.teredo:
            return False
        carried = _carried_ipv4(address)
        if carried is not None:
            return is_public_address(str(carried))
        if address.is_site_local:
            return False
    return address.is_global and not (
        address.is_multicast
        or address.is_unspecified
        or address.is_reserved
        or address.is_loopback
        or address.is_link_local
    )


def _look_up(host: str, port: int) -> List[Endpoint]:
    """Every address of a host. The only place a requested name is looked up."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [(family, kind, proto, where) for family, kind, proto, _, where in found]


def _is_known_public(host: str) -> bool:
    name = host.lower()
    return any(name == site or name.endswith(f".{site}") for site in _KNOWN_PUBLIC)


def _is_placeholder(text: str) -> bool:
    """Whether an address is one that some DNS tools answer every name with."""
    try:
        return ipaddress.ip_address(text) in _PLACEHOLDERS
    except ValueError:
        return False


def _require_public(endpoints: List[Endpoint], host: str, tls: bool) -> None:
    """Refuse a host unless every address it has may be used.

    A placeholder address is accepted for a supported site over https: there the
    certificate proves that the DNS tool passed the connection on to that site.
    """
    placeholders = tls and _is_known_public(host)
    addresses = [str(where[0]) for *_, where in endpoints]
    if not addresses or not all(
        is_public_address(address) or (placeholders and _is_placeholder(address))
        for address in addresses
    ):
        raise AddressNotPublicError()


def _connect_to(endpoint: Endpoint, timeout: Any) -> socket.socket:
    family, kind, proto, where = endpoint
    connection = socket.socket(family, kind, proto)
    try:
        if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:  # type: ignore[attr-defined]
            connection.settimeout(timeout)
        connection.connect(where)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except BaseException:
        connection.close()
        raise
    return connection


def connect_public(
    host: str, port: int, timeout: Any, tls: bool = False
) -> socket.socket:
    """Connect to a host, to an address that was just found to be public.

    Raises AddressNotPublicError when the name does not exist too, so that the answer
    does not tell which names exist on the server's network.
    """
    try:
        endpoints = _look_up(host, port)
    except (OSError, UnicodeError):
        raise AddressNotPublicError() from None
    _require_public(endpoints, host, tls)
    error: Optional[OSError] = None
    for endpoint in endpoints:
        try:
            return _connect_to(endpoint, timeout)
        except OSError as failed:
            error = failed
    raise error or OSError("could not connect")


class PublicHTTPConnection(http.client.HTTPConnection):
    """An HTTP connection that checks the address it connects to."""

    def connect(self) -> None:
        self.sock = connect_public(self.host, self.port, self.timeout)


class PublicHTTPSConnection(http.client.HTTPSConnection):
    """The same over TLS. The certificate is checked for the name, not the address."""

    def connect(self) -> None:
        raw = connect_public(self.host, self.port, self.timeout, tls=True)
        try:
            self.sock = _tls_context().wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def _tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["http/1.1"])
    return context


def _is_ambiguous_ipv4(host: str) -> bool:
    """An IPv4 address that a proxy could read as another one, like 010.0.0.1."""
    if not _NUMERIC_HOST.search(host):
        return False
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        return True
    return False


def _check_proxied_host(request: Any) -> None:
    """Refuse a host that is not public before a proxy is asked for it.

    The proxy makes the connection, but the host has to be public as seen from here.
    The proxy looks the name up again and could get another address. It is not given the
    checked address, because proxies that filter by site name would refuse that, so the
    proxy's own rules have to cover this (see SECURITY.md).
    Only plain host names are accepted, because another spelling could mean something
    else to the proxy.
    """
    try:
        parts = urlsplit(request.full_url)
        host, port = (parts.hostname or "").lower(), parts.port or 443
    except ValueError:
        raise AddressNotPublicError() from None
    if parts.netloc != request.host or not _PLAIN_HOST.match(parts.netloc):
        raise AddressNotPublicError()
    if _is_ambiguous_ipv4(host):
        raise AddressNotPublicError()
    try:
        endpoints = _look_up(host, port)
    except (OSError, UnicodeError):
        if _is_known_public(host):
            return
        raise AddressNotPublicError() from None
    _require_public(endpoints, host, tls=parts.scheme.lower() == "https")


class _ProxyHandler(urllib.request.ProxyHandler):
    """Uses the operator's proxy settings, after checking the requested host."""

    def proxy_open(self, req: Any, proxy: str, type: str) -> Any:
        if getattr(req, _PROXIED, False):
            return super().proxy_open(req, proxy, type)
        if req.host and urllib.request.proxy_bypass(req.host):
            return None  # connects directly, where the address is checked
        _check_proxied_host(req)
        setattr(req, _PROXIED, True)
        return super().proxy_open(req, proxy, type)


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: Any) -> Any:
        if getattr(req, _PROXIED, False):
            return super().http_open(req)
        return self.do_open(PublicHTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: Any) -> Any:
        if getattr(req, _PROXIED, False):
            return super().https_open(req)
        return self.do_open(PublicHTTPSConnection, req)


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Only follow http(s) redirects; drop credentials on cross-host or https-to-http hops.

    The proxy's login is always dropped: the next hop may not use the proxy, and
    urllib adds it again when it does.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme.lower() not in ALLOWED_SCHEMES:
            raise urllib.error.HTTPError(
                newurl, code, "Redirect to disallowed URL scheme", headers, fp
            )
        new_request = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_request is None:
            return None
        new_request.remove_header("Proxy-authorization")
        old = urlsplit(req.full_url)
        if (
            target.netloc.lower() != old.netloc.lower()
            or target.scheme.lower() != "https"
        ):
            new_request.remove_header("Authorization")
        return new_request


class NoRedirectProcessor(urllib.request.HTTPErrorProcessor):
    """Return every response as-is so redirects can be handled manually."""

    def http_response(self, request, response):
        return response

    https_response = http_response


def build_opener(follow_redirects: bool = True) -> urllib.request.OpenerDirector:
    """An opener for http(s) only, whose connections all go through the checks above."""
    opener = urllib.request.OpenerDirector()
    handlers: List[urllib.request.BaseHandler] = [
        _ProxyHandler(),
        _HTTPHandler(),
        _HTTPSHandler(),
        urllib.request.UnknownHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
    ]
    if follow_redirects:
        handlers += [SafeRedirectHandler(), urllib.request.HTTPErrorProcessor()]
    else:
        handlers.append(NoRedirectProcessor())
    for handler in handlers:
        opener.add_handler(handler)
    return opener
