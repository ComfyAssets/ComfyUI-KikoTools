"""Same-origin and JSON checks of the POST routes."""

import asyncio

import pytest

from kikotools.base.request_guard import is_same_origin_request, read_json_post

HOST = {"Host": "pc:8188"}


@pytest.mark.parametrize(
    "headers,scheme,same",
    [
        ({**HOST, "Origin": "http://pc:8188"}, "http", True),
        ({**HOST, "Origin": "http://PC.:8188"}, "http", True),
        ({"Host": "pc", "Origin": "http://pc:80"}, "http", True),
        ({"Host": "pc", "Origin": "https://pc"}, "http", True),  # a proxy ended TLS
        ({"Host": "pc", "Origin": "http://pc"}, "https", False),
        ({**HOST, "Origin": "http://pc:8189"}, "http", False),
        ({**HOST, "Origin": "http://other:8188"}, "http", False),
        ({**HOST, "Origin": "null"}, "http", False),
        ({**HOST, "Origin": "http://pc:8188/x"}, "http", False),
        ({**HOST, "Origin": "http://me@pc:8188"}, "http", False),
        ({**HOST, "Origin": "http://pc:bad"}, "http", False),
        ({**HOST}, "http", False),
        ({"Origin": "http://pc"}, "http", False),
        ({"Host": "pc:bad", "Origin": "http://pc"}, "http", False),
        (
            {"Host": "up:1", "X-Forwarded-Host": "site, up", "Origin": "https://site"},
            "http",
            True,
        ),
        (
            {"Host": "site", "X-Forwarded-Proto": "https", "Origin": "http://site"},
            "http",
            False,
        ),
        (
            {**HOST, "Origin": "http://pc:8188", "Sec-Fetch-Site": "same-origin"},
            "http",
            True,
        ),
        (
            {**HOST, "Origin": "http://pc:8188", "Sec-Fetch-Site": "same-site"},
            "http",
            False,
        ),
    ],
)
def test_same_origin(headers, scheme, same):
    assert is_same_origin_request(headers, scheme) is same


def test_read_json_post(json_post):
    def status(request):
        return (asyncio.run(read_json_post(request))[1] or (200,))[0]

    assert asyncio.run(read_json_post(json_post({"a": 1}))) == ({"a": 1}, None)
    assert status(json_post({}, content_type="text/plain")) == 415
    assert status(json_post({}, headers={"Origin": "http://other"})) == 403
    assert status(json_post(ValueError("bad"))) == 400
    assert status(json_post([1])) == 400
