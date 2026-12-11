"""What the shared cases do not cover: the client's own surface, with no server."""

from __future__ import annotations

import httpx
import pytest

from prawnwire import AsyncPrawnwire, Prawnwire, PrawnwireError, __version__, _http

KEY = "pw_live_abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ"


def test_api_key_never_appears_in_text_forms() -> None:
    client = Prawnwire(KEY)
    error = PrawnwireError(status=401, code="unauthorized", message="This API key is not valid.")
    texts = [repr(client), repr(AsyncPrawnwire(KEY)), repr(error), str(error), repr(client._t)]
    assert all(KEY not in text for text in texts)


def test_user_agent_names_python_and_the_version() -> None:
    assert f"prawnwire-python/{__version__}" == _http.USER_AGENT


def test_a_client_you_pass_in_is_used_and_left_open() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": []})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    with Prawnwire(KEY, http_client=http_client) as client:
        assert client.domains.list() == []
    assert [request.url.path for request in seen] == ["/v1/domains"]
    assert not http_client.is_closed
    http_client.close()


def test_retry_after_date_is_whole_seconds_and_never_negative() -> None:
    assert _http.parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0
    future = _http.parse_retry_after("Fri, 01 Jan 2100 00:00:00 GMT")
    assert future is not None and future > 0
    assert _http.parse_retry_after(" 12 ") == 12
    assert _http.parse_retry_after("-5") is None
    assert _http.parse_retry_after(None) is None


def test_a_2xx_of_an_unexpected_shape_is_invalid_response() -> None:
    http_client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"x": 1})))
    with Prawnwire(KEY, http_client=http_client) as client, pytest.raises(PrawnwireError) as caught:
        client.domains.list()
    assert (caught.value.status, caught.value.code) == (200, "invalid_response")
