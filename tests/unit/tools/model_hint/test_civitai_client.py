"""What is sent to Civitai, and what each way it can answer turns into."""

import http.client
import io
import json
import socket
import urllib.error

import pytest

from kikotools.tools.model_downloader.public_network import AddressNotPublicError
from kikotools.tools.model_hint import civitai_client as client
from kikotools.tools.model_hint.civitai_client import CivitaiError, fetch_by_hash
from tests.unit.tools.model_downloader.test_public_network import (  # noqa: F401
    PUBLIC,
    internet,
    no_proxy_settings,
    redirect,
    site,
)

SHA = "ab" * 32
JSON = {"Content-Type": "application/json; charset=utf-8"}


class Response(io.BytesIO):
    def __init__(self, body, headers=None):
        super().__init__(body)
        self.headers = http.client.HTTPMessage()
        for name, value in (JSON if headers is None else headers).items():
            self.headers[name] = value


class Opener:
    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def civitai(monkeypatch):
    monkeypatch.setattr(client, "resolve_token", lambda provider: None)

    def answer_with(answer):
        opener = Opener(answer)
        monkeypatch.setattr(client, "build_opener", lambda: opener)
        return opener

    return answer_with


def http_error(status):
    return urllib.error.HTTPError(
        client.BY_HASH_URL, status, "no", http.client.HTTPMessage(), io.BytesIO(b"x")
    )


class TestRequest:
    def test_only_the_hash_is_sent(self, civitai):
        opener = civitai(Response(b'{"id": 1}'))
        assert fetch_by_hash(SHA) == {"id": 1}
        [(request, timeout)] = opener.requests
        assert request.full_url == (
            f"https://civitai.com/api/v1/model-versions/by-hash/{SHA}"
        )
        assert request.get_method() == "GET" and request.data is None
        assert set(request.headers) == {"User-agent", "Accept"}
        assert timeout == client.TIMEOUT

    def test_the_servers_token_is_a_header(self, civitai, monkeypatch):
        monkeypatch.setattr(client, "resolve_token", {"civitai": "t"}.get)
        opener = civitai(Response(b"{}"))
        fetch_by_hash(SHA)
        request = opener.requests[0][0]
        assert request.get_header("Authorization") == "Bearer t"
        assert "t" not in request.full_url.split("/by-hash/")[1]

    def test_anything_but_a_hash_is_not_sent(self, civitai):
        opener = civitai(Response(b"{}"))
        with pytest.raises(ValueError):
            fetch_by_hash("../models?name=x")
        assert opener.requests == []


class TestAnswers:
    def test_not_on_civitai_is_none(self, civitai):
        civitai(http_error(404))
        assert fetch_by_hash(SHA) is None

    @pytest.mark.parametrize(
        "failure,message",
        [
            (http_error(429), client.RATE_LIMITED),
            (http_error(500), client.UNREACHABLE),
            (http_error(503), client.UNREACHABLE),
            (http_error(401), "refused the request (HTTP 401)"),
            (http_error(403), "refused the request (HTTP 403)"),
            (http_error(302), client.BAD_ANSWER),
            (http_error(400), client.BAD_ANSWER),
            (urllib.error.URLError(socket.timeout()), client.UNREACHABLE),
            (TimeoutError(), client.UNREACHABLE),
            (http.client.IncompleteRead(b""), client.UNREACHABLE),
            (AddressNotPublicError(), client.UNREACHABLE),
        ],
    )
    def test_each_failure_has_its_message(self, civitai, failure, message):
        civitai(failure)
        with pytest.raises(CivitaiError) as caught:
            fetch_by_hash(SHA)
        assert message in str(caught.value)

    @pytest.mark.parametrize(
        "body,headers",
        [
            (b"[]", None),
            (b"{", None),
            (b"\xff", None),
            (b"[" * 200_000, None),
            (b"{}", {"Content-Type": "text/html"}),
            (b"{}", {}),
        ],
    )
    def test_a_bad_answer(self, civitai, body, headers):
        civitai(Response(body, headers))
        with pytest.raises(CivitaiError, match="could not be read"):
            fetch_by_hash(SHA)

    def test_an_endless_answer_is_cut_off(self, civitai, monkeypatch):
        monkeypatch.setattr(client, "MAX_BYTES", 100)
        response = Response(json.dumps({"description": "x" * 100_000}).encode())
        civitai(response)
        with pytest.raises(CivitaiError, match="could not be read"):
            fetch_by_hash(SHA)
        assert response.closed

    def test_a_slow_answer_is_cut_off(self, civitai, monkeypatch):
        class Slow(Response):
            def read1(self, size=-1):
                clock[0] += 10
                return b" "

        clock = [0.0]
        monkeypatch.setattr(client.time, "monotonic", lambda: clock[0])
        civitai(Slow(b""))
        with pytest.raises(CivitaiError, match="could not be reached"):
            fetch_by_hash(SHA)
        assert clock[0] <= client.DEADLINE + 10


class TestRedirect:
    def test_the_token_stays_with_civitai(
        self, internet, site, monkeypatch  # noqa: F811
    ):
        base = "http://files.example/by-hash/"
        monkeypatch.setattr(client, "BY_HASH_URL", base)
        monkeypatch.setattr(client, "resolve_token", lambda provider: "t")
        site.pages[("files.example", f"/by-hash/{SHA}")] = redirect(
            "http://cdn.example/x"
        )
        site.pages[("cdn.example", "/x")] = (200, JSON, b'{"id": 1}')
        assert fetch_by_hash(SHA) == {"id": 1}
        first, second = [headers for _, _, headers in site.requests]
        assert first["Authorization"] == "Bearer t"
        assert second["Authorization"] is None
        assert internet.connections == [(PUBLIC, 80)] * 2
