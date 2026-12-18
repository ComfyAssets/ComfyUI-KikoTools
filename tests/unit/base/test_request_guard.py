"""Same-origin and JSON checks of the POST routes."""

import asyncio

import pytest

from kikotools.base.request_guard import is_same_origin_request, read_json_post

HOST = {"Host": "pc:8188"}


@pytest.mark.parametrize(
    "headers,same",
    [
        ({**HOST, "Origin": "http://pc:8188"}, True),
        ({**HOST, "Origin": "http://PC.:8188"}, True),
        ({"Host": "pc", "Origin": "http://pc:80"}, True),
        ({"Host": "pc", "Origin": "https://pc"}, True),  # a proxy ended TLS
        ({**HOST, "Origin": "http://pc:8189"}, False),
        ({**HOST, "Origin": "http://other:8188"}, False),
        ({**HOST, "Origin": "null"}, False),
        ({**HOST, "Origin": "http://pc:8188/x"}, False),
        ({**HOST, "Origin": "http://me@pc:8188"}, False),
        ({**HOST, "Origin": "http://pc:bad"}, False),
        ({**HOST, "Origin": "ftp://pc:8188"}, False),
        ({**HOST}, False),
        ({"Origin": "http://pc"}, False),
        ({"Host": "pc:bad", "Origin": "http://pc"}, False),
        (
            {"Host": "up:1", "X-Forwarded-Host": "site, up", "Origin": "https://site"},
            True,
        ),
        # An outer proxy ended TLS and an inner one only saw http.
        (
            {"Host": "site", "X-Forwarded-Proto": "http", "Origin": "https://site"},
            True,
        ),
        (
            {"Host": "pc:80", "X-Forwarded-Proto": "http", "Origin": "https://pc"},
            False,
        ),
        ({**HOST, "Origin": "http://pc:8188", "Sec-Fetch-Site": "same-origin"}, True),
        ({**HOST, "Origin": "http://pc:8188", "Sec-Fetch-Site": "same-site"}, False),
        # The http page of a site posting to its https one is cross-site too.
        ({"Host": "pc", "Origin": "http://pc", "Sec-Fetch-Site": "cross-site"}, False),
    ],
)
def test_same_origin(headers, same):
    assert is_same_origin_request(headers) is same


def test_refusal_names_the_reverse_proxy(json_post):
    request = json_post({}, headers={"Origin": "http://other"})
    status, text = asyncio.run(read_json_post(request))[1]
    assert status == 403
    assert "reverse proxy" in text and "X-Forwarded-Host" in text


def test_read_json_post(json_post):
    def status(request):
        return (asyncio.run(read_json_post(request))[1] or (200,))[0]

    assert asyncio.run(read_json_post(json_post({"a": 1}))) == ({"a": 1}, None)
    assert status(json_post({}, content_type="text/plain")) == 415
    assert status(json_post({}, headers={"Origin": "http://other"})) == 403
    assert status(json_post(ValueError("bad"))) == 400
    assert status(json_post([1])) == 400
