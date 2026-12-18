"""Downloads only connect to public internet addresses, on every hop.

Name lookups and connections are replaced: no test here uses the real network. The
last class sends real HTTP to a server on this machine that stands in for the internet.
"""

import http.client
import http.server
import os
import socket
import ssl
import threading
import urllib.error
import urllib.request

import pytest

from kikotools.tools.model_downloader import public_network as net
from kikotools.tools.model_downloader.civitai import CivitAIDownloader
from kikotools.tools.model_downloader.custom import CustomDownloader
from kikotools.tools.model_downloader.huggingface import HuggingFaceDownloader
from kikotools.tools.model_downloader.node import ModelDownloaderNode

PUBLIC = "93.184.216.34"
PUBLIC_6 = "2606:2800:220:1:248:1893:25c8:1946"


@pytest.fixture(autouse=True)
def no_proxy_settings(monkeypatch):
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})


class Internet:
    """Fake name lookups, and a record of every lookup and connection."""

    def __init__(self):
        self.names = {}
        self.lookups = []
        self.connections = []
        self.server = None

    def getaddrinfo(self, host, port, *args, **kwargs):
        self.lookups.append(host)
        answers = self.names.get(host)
        if answers is None:
            raise socket.gaierror(-2, "Name or service not known")
        if answers and isinstance(answers[0], list):  # a different answer each time
            answers = answers.pop(0)
        found = []
        for address in answers:
            where = (address, port)
            family = socket.AF_INET
            if ":" in address:
                family, where = socket.AF_INET6, (address, port, 0, 0)
            found.append((family, socket.SOCK_STREAM, 6, "", where))
        return found


@pytest.fixture
def internet(monkeypatch):
    fake = Internet()
    real_connect = socket.socket.connect

    def connect(self, where):
        fake.connections.append(where[:2])
        if fake.server is None:
            raise ConnectionRefusedError(111, "Connection refused")
        return real_connect(self, fake.server)

    monkeypatch.setattr(socket, "getaddrinfo", fake.getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)
    return fake


@pytest.mark.parametrize(
    "address",
    [PUBLIC, "8.8.8.8", PUBLIC_6, f"::ffff:{PUBLIC}", "64:ff9b::808:808"]
    + ["2002:808:808::1"],
)
def test_public(address):
    assert net.is_public_address(address)


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "0.0.0.0", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254"]
    + ["100.64.0.1", "198.18.0.1", "224.0.0.1", "239.1.1.1", "240.0.0.1"]
    + ["255.255.255.255", "192.0.2.1"]
    + ["::", "::1", "fe80::1", "fe80::1%eth0", "fc00::1", "fd00:ec2::254", "ff02::1"]
    + ["fec0::1", "2001:db8::1", "::127.0.0.1"]
    + ["::ffff:127.0.0.1", "::ffff:10.0.0.1", "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe"]
    + ["2002:7f00:1::", "2002:c0a8:101::1", "2001:0:4136:e378:8000:63bf:3fff:fdd2"]
    + ["64:ff9b:1::808:808", "localhost", ""],
)
def test_not_public(address):
    assert not net.is_public_address(address)


class TestRefusals:
    @pytest.mark.parametrize(
        "host,answers",
        [
            ("internal.example", ["10.0.0.5"]),
            ("mixed.example", [PUBLIC, "192.168.1.10"]),
            ("mixed6.example", [PUBLIC, "::1"]),
            ("localhost", ["127.0.0.1"]),
            ("localhost.", ["127.0.0.1"]),
            ("2130706433", ["127.0.0.1"]),
            ("0177.0.0.1", ["127.0.0.1"]),
            ("127.1", ["127.0.0.1"]),
            ("[::1]", ["::1"]),
            ("missing.example", None),
        ],
    )
    @pytest.mark.parametrize("scheme", ["http", "https"])
    def test_one_answer_and_no_connection(
        self, internet, tmp_path, host, answers, scheme
    ):
        internet.names[host.strip("[]")] = answers
        downloader = CustomDownloader(models_root=str(tmp_path))
        with pytest.raises(ValueError) as caught:
            downloader.download(f"{scheme}://{host}/m.bin", str(tmp_path))
        assert str(caught.value) == net.REFUSED
        assert internet.connections == []

    @pytest.mark.parametrize(
        "url", ["http://public.example@intranet/x.bin", "http://[fe80::1%25eth0]/x.bin"]
    )
    def test_odd_urls(self, internet, tmp_path, url):
        internet.names.update({"public.example": [PUBLIC], "intranet": ["10.0.0.1"]})
        internet.names["fe80::1%eth0"] = ["fe80::1%eth0"]
        with pytest.raises(ValueError, match="public internet"):
            CustomDownloader(models_root=str(tmp_path)).download(url, str(tmp_path))
        assert internet.connections == []

    def test_the_node_does_not_say_what_is_there(self, internet, comfy):
        internet.names["here.example"] = ["10.0.0.5"]
        (comfy.models / "checkpoints").mkdir()
        texts = {
            ModelDownloaderNode().download_model(url, "models/checkpoints")["ui"][
                "text"
            ][0]
            for url in ("http://here.example/a.bin", "http://gone.example/a.bin")
        }
        assert texts == {f"Download failed: {net.REFUSED}"}


class TestConnecting:
    def test_the_checked_address_is_used_and_the_name_is_looked_up_once(self, internet):
        # The second answer is what a rebinding name server would give.
        internet.names["a.example"] = [[PUBLIC], ["127.0.0.1"]]
        with pytest.raises(OSError):
            net.build_opener().open("http://a.example/x")
        assert internet.lookups == ["a.example"]
        assert internet.connections == [(PUBLIC, 80)]

    def test_every_address_is_tried(self, internet):
        internet.names["a.example"] = [PUBLIC_6, PUBLIC]
        with pytest.raises(OSError):
            net.build_opener().open("https://a.example/x")
        assert internet.connections[-1] == (PUBLIC, 443)

    def test_tls_checks_the_name_and_not_the_address(self, internet, monkeypatch):
        internet.names["a.example"] = [PUBLIC]
        monkeypatch.setattr(net, "connect_public", lambda *a, **k: socket.socket())
        seen = {}

        def wrap(context, raw, server_hostname=None, **kwargs):
            raw.close()
            seen.update(
                name=server_hostname,
                checks=context.check_hostname,
                mode=context.verify_mode,
            )
            raise ssl.SSLError("stop here")

        monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
        with pytest.raises(urllib.error.URLError):
            net.build_opener().open("https://a.example/x")
        assert seen == {
            "name": "a.example",
            "checks": True,
            "mode": ssl.CERT_REQUIRED,
        }

    @pytest.mark.parametrize(
        "url", ["file:///etc/hosts", "ftp://a.example/x", "data:,x"]
    )
    def test_other_schemes_have_no_handler(self, internet, url):
        with pytest.raises(urllib.error.URLError):
            net.build_opener().open(url)
        assert internet.lookups == []


class TestPlaceholderAddresses:
    """Some DNS tools answer every name with an address from 198.18.0.0/15."""

    FAKE = "198.18.0.7"

    def attempt(self, internet, url, answers):
        host = urllib.request.Request(url).host
        internet.names[host] = answers
        try:
            net.build_opener().open(url)
        except net.AddressNotPublicError:
            return "refused"
        except OSError:
            return "connected"

    @pytest.mark.parametrize(
        "host", ["huggingface.co", "cas-bridge.xethub.hf.co", "civitai.com"]
    )
    @pytest.mark.parametrize("address", [FAKE, "198.19.255.254"])
    def test_supported_sites_over_https(self, internet, host, address):
        url = f"https://{host}/x"
        assert self.attempt(internet, url, [address]) == "connected"
        assert internet.connections == [(address, 443)]

    @pytest.mark.parametrize(
        "url,answers",
        [
            ("http://huggingface.co/x", [FAKE]),
            ("https://files.example/x", [FAKE]),
            ("https://nothuggingface.co/x", [FAKE]),
            ("https://huggingface.co.files.example/x", [FAKE]),
            ("https://huggingface.co/x", ["10.0.0.1"]),
            ("https://huggingface.co/x", ["127.0.0.1"]),
            ("https://huggingface.co/x", ["198.20.0.1", "169.254.169.254"]),
            ("https://huggingface.co/x", [FAKE, "192.168.1.1"]),
            ("https://huggingface.co/x", [f"::ffff:{FAKE}"]),
        ],
    )
    def test_everything_else_stays_refused(self, internet, url, answers):
        assert self.attempt(internet, url, answers) == "refused"
        assert internet.connections == []


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.headers["Host"], self.path, self.headers))
        status, headers, body = self.server.pages[(self.headers["Host"], self.path)]
        self.send_response(status)
        for name, value in {"Content-Length": str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site(internet):
    server = http.server.HTTPServer(("127.0.0.1", 0), Site)
    server.pages, server.requests = {}, []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    internet.server = server.server_address
    internet.names["files.example"] = [PUBLIC]
    internet.names["cdn.example"] = [PUBLIC]
    internet.names["inside.example"] = ["192.168.1.1"]
    yield server
    server.shutdown()
    server.server_close()


def redirect(to):
    return 302, {"Location": to}, b""


class TestRealRequests:
    def test_download_keeps_the_name_in_the_host_header(self, internet, site, tmp_path):
        site.pages[("files.example", "/m.bin")] = (200, {}, b"model")
        saved = CustomDownloader(models_root=str(tmp_path)).download(
            "http://files.example/m.bin", str(tmp_path)
        )
        assert open(saved, "rb").read() == b"model"
        assert internet.connections == [(PUBLIC, 80)]

    def test_redirect_to_another_public_host_without_the_token(
        self, internet, site, tmp_path
    ):
        site.pages[("files.example", "/m.bin")] = redirect("http://cdn.example/b.bin")
        site.pages[("cdn.example", "/b.bin")] = (200, {}, b"model")
        CustomDownloader(token="t", models_root=str(tmp_path)).download(
            "http://files.example/m.bin", str(tmp_path)
        )
        first, second = [headers for _, _, headers in site.requests]
        assert first["Authorization"] == "Bearer t"
        assert second["Authorization"] is None

    @pytest.mark.parametrize(
        "target", ["http://inside.example/x.bin", "http://127.0.0.1/x.bin"]
    )
    def test_redirect_to_a_private_address_is_refused(
        self, internet, site, tmp_path, target
    ):
        internet.names["127.0.0.1"] = ["127.0.0.1"]
        site.pages[("files.example", "/m.bin")] = redirect(target)
        with pytest.raises(ValueError, match="public internet"):
            CustomDownloader(models_root=str(tmp_path)).download(
                "http://files.example/m.bin", str(tmp_path)
            )
        assert len(site.requests) == 1 and len(internet.connections) == 1
        assert os.listdir(tmp_path) == []

    @pytest.mark.parametrize(
        "downloader,url,first",
        [
            (
                CivitAIDownloader,
                "https://civitai.com/api/download/models/1",
                "civitai.com",
            ),
            (
                HuggingFaceDownloader,
                "https://huggingface.co/a/b/resolve/main/m.bin",
                "huggingface.co",
            ),
        ],
    )
    def test_the_other_downloaders_check_redirects_too(
        self, internet, site, tmp_path, monkeypatch, downloader, url, first
    ):
        # Plain HTTP stands in for TLS here; the address check is the same code.
        monkeypatch.setattr(net, "_tls_context", lambda: PlainTLS())
        internet.names[first] = [PUBLIC]
        site.pages[(first, url.split(first)[1])] = redirect(
            "https://inside.example/x.bin"
        )
        with pytest.raises(ValueError, match="public internet"):
            downloader(token="t", models_root=str(tmp_path)).download(
                url, str(tmp_path)
            )
        assert internet.connections == [(PUBLIC, 443)]

    @pytest.mark.parametrize(
        "target,allowed",
        [
            ("https://cdn-lfs.hf.co/x.bin", True),
            ("http://cdn-lfs.hf.co/x.bin", False),
            ("https://files.example/x.bin", False),
        ],
    )
    def test_placeholder_addresses_after_a_redirect(
        self, internet, site, tmp_path, monkeypatch, target, allowed
    ):
        monkeypatch.setattr(net, "_tls_context", lambda: PlainTLS())
        for name in ("huggingface.co", "cdn-lfs.hf.co", "files.example"):
            internet.names[name] = ["198.18.0.7"]
        path = "/a/b/resolve/main/m.bin"
        site.pages[("huggingface.co", path)] = redirect(target)
        site.pages[("cdn-lfs.hf.co", "/x.bin")] = (200, {}, b"model")
        downloader = HuggingFaceDownloader(models_root=str(tmp_path))
        url = f"https://huggingface.co{path}"
        if allowed:
            assert os.path.isfile(downloader.download(url, str(tmp_path)))
            return
        with pytest.raises(ValueError, match="public internet"):
            downloader.download(url, str(tmp_path))
        assert len(internet.connections) == 1


class TestProxyPassword:
    """The operator's proxy login is for the proxy, never for a site."""

    LOGIN = "http://user:pass@10.9.9.9:3128"

    @pytest.fixture
    def settings(self, internet, site, monkeypatch):
        chosen = {}
        monkeypatch.setattr(urllib.request, "getproxies", lambda: chosen)
        monkeypatch.setattr(
            urllib.request, "proxy_bypass", lambda host: host.startswith("cdn.")
        )
        monkeypatch.setattr(net, "_tls_context", lambda: PlainTLS())
        internet.names["10.9.9.9"] = ["10.9.9.9"]
        return chosen

    def sent(self, site):
        return [headers["Proxy-Authorization"] for _, _, headers in site.requests]

    def test_proxy_for_https_only(self, site, settings, monkeypatch, tmp_path):
        settings["https"] = self.LOGIN

        # The stand-in proxy has no CONNECT: answer the https hop from here.
        def https_open(handler, request):
            assert request.has_header("Proxy-authorization")
            request._tunnel_host = None
            return handler.do_open(http.client.HTTPConnection, request)

        monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
        for host in ("10.9.9.9:3128", "files.example"):
            site.pages[(host, "/m.bin")] = redirect("http://files.example/plain.bin")
        site.pages[("files.example", "/plain.bin")] = (200, {}, b"model")
        CustomDownloader(models_root=str(tmp_path)).download(
            "https://files.example/m.bin", str(tmp_path)
        )
        assert self.sent(site)[-1] is None

    def test_redirect_to_a_host_without_the_proxy(self, site, settings, tmp_path):
        settings["http"] = self.LOGIN
        url = "http://files.example/m.bin"
        site.pages[("files.example", url)] = redirect("http://cdn.example/plain.bin")
        site.pages[("cdn.example", "/plain.bin")] = (200, {}, b"model")
        CustomDownloader(models_root=str(tmp_path)).download(url, str(tmp_path))
        first, second = self.sent(site)
        assert first.startswith("Basic ") and second is None

    def test_the_next_hop_through_the_proxy_gets_it_again(
        self, site, settings, tmp_path
    ):
        settings["http"] = self.LOGIN
        url, other = "http://files.example/m.bin", "http://files.example/n.bin"
        site.pages[("files.example", url)] = redirect(other)
        site.pages[("files.example", other)] = (200, {}, b"model")
        CustomDownloader(models_root=str(tmp_path)).download(url, str(tmp_path))
        first, second = self.sent(site)
        assert first and first == second


class PlainTLS:
    def wrap_socket(self, raw, server_hostname=None):
        return raw


class TestProxy:
    @pytest.fixture
    def proxy(self, internet, site, monkeypatch):
        """The operator's proxy, on a private address as they usually are."""
        settings = {"http": "http://10.9.9.9:3128", "https": "http://10.9.9.9:3128"}
        monkeypatch.setattr(urllib.request, "getproxies", lambda: settings)
        monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: False)
        internet.names["10.9.9.9"] = ["10.9.9.9"]
        return site

    def test_public_hosts_go_through_it(self, internet, proxy, tmp_path):
        page = ("files.example", "http://files.example/m.bin")
        proxy.pages[page] = (200, {}, b"model")
        CustomDownloader(models_root=str(tmp_path)).download(page[1], str(tmp_path))
        assert internet.connections == [("10.9.9.9", 3128)]

    def test_a_supported_site_works_without_name_lookups(
        self, internet, proxy, tmp_path
    ):
        page = ("cdn-lfs.hf.co", "http://cdn-lfs.hf.co/m.bin")
        proxy.pages[page] = (200, {}, b"model")
        CustomDownloader(models_root=str(tmp_path)).download(page[1], str(tmp_path))
        assert len(proxy.requests) == 1

    @pytest.mark.parametrize(
        "url",
        ["http://inside.example/x.bin", "https://inside.example/x.bin"]
        + ["http://127.0.0.1/x.bin", "http://127%2e0.0.1/x.bin", "http://[::1]/x.bin"]
        + ["http://0x7f.1/x.bin", "http://2130706433/x.bin", "http://127.1/x.bin"]
        + ["http://wiki/x.bin", "http://localhost/x.bin", "http://nas.local/x.bin"]
        + ["http://010.0.0.1/x.bin", "http://8.8.010.8/x.bin", "http://0x8.8.8.8/x.bin"]
        + ["http://010.0.0.1./x.bin", "http://134744072/x.bin", "http://8.8.2056/x.bin"]
        + ["http://unknown.example/x.bin", "http://nothuggingface.co/x.bin"]
        + ["http://me@files.example/x.bin", "http://10.0.0.1\\@files.example/x.bin"],
    )
    def test_other_hosts_are_refused_before_it_is_asked(
        self, internet, proxy, tmp_path, url
    ):
        internet.names["127.0.0.1"] = ["127.0.0.1"]
        # This computer reads these as a public address; a proxy may read another one.
        for odd in ("010.0.0.1", "010.0.0.1.", "8.8.010.8", "0x8.8.8.8"):
            internet.names[odd] = ["8.0.0.1"]
        for odd in ("134744072", "8.8.2056"):
            internet.names[odd] = ["8.8.8.8"]
        with pytest.raises(ValueError, match="public internet"):
            CustomDownloader(models_root=str(tmp_path)).download(url, str(tmp_path))
        assert internet.connections == []

    def test_a_plain_public_address_goes_through_it(self, internet, proxy, tmp_path):
        internet.names["8.8.8.8"] = ["8.8.8.8"]
        page = ("8.8.8.8", "http://8.8.8.8/m.bin")
        proxy.pages[page] = (200, {}, b"model")
        CustomDownloader(models_root=str(tmp_path)).download(page[1], str(tmp_path))
        assert len(proxy.requests) == 1

    @pytest.mark.parametrize(
        "url,asked",
        [
            ("https://huggingface.co/x.bin", True),
            ("http://huggingface.co/x.bin", False),
            ("https://files.example/x.bin", False),
        ],
    )
    def test_placeholder_addresses_behind_it(self, internet, proxy, url, asked):
        internet.names[url.split("/")[2]] = ["198.18.0.7"]
        # The stand-in proxy has no CONNECT, so a request that reaches it fails there.
        with pytest.raises((OSError, net.AddressNotPublicError)) as caught:
            net.build_opener().open(url)
        refused = isinstance(caught.value, net.AddressNotPublicError)
        assert refused is not asked
        assert bool(internet.connections) is asked

    def test_a_redirect_is_checked_behind_it(self, internet, proxy, tmp_path):
        page = ("files.example", "http://files.example/m.bin")
        proxy.pages[page] = redirect("http://inside.example/x.bin")
        with pytest.raises(ValueError, match="public internet"):
            CustomDownloader(models_root=str(tmp_path)).download(page[1], str(tmp_path))
        assert len(proxy.requests) == 1

    def test_a_host_that_bypasses_it_is_checked_directly(
        self, internet, proxy, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: True)
        with pytest.raises(ValueError, match="public internet"):
            CustomDownloader(models_root=str(tmp_path)).download(
                "http://inside.example/x.bin", str(tmp_path)
            )
        assert internet.connections == []


def test_tls_needs_version_1_2_or_newer():
    context = net._tls_context()
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
