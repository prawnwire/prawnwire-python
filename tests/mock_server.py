"""The conformance mock server (section 3 of the conformance README): a real HTTP server on 127.0.0.1."""

from __future__ import annotations

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl

HANG_SECONDS = 20.0


def same(actual: Any, expected: Any) -> bool:
    """Deep equality where ``True`` is not ``1`` and a string is not a number. Key order is ignored."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return isinstance(actual, bool) and isinstance(expected, bool) and actual == expected
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return actual == expected
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(same(actual[k], expected[k]) for k in expected)
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(same(a, e) for a, e in zip(actual, expected))
    return type(actual) is type(expected) and actual == expected


def mismatch_reason(expected: dict[str, Any], method: str, target: str, headers: Any, body: bytes) -> str | None:
    """Why the request the server saw differs from ``case.request``, or ``None`` when it matches."""
    if method != expected["method"]:
        return f"method {method} != {expected['method']}"
    raw_path, _, raw_query = target.partition("?")
    if raw_path != "/v1" + expected["path"]:
        return f"path {raw_path} != /v1{expected['path']}"

    pairs = parse_qsl(raw_query, keep_blank_values=True)
    query = dict(pairs)
    if len(query) != len(pairs):
        return f"duplicate query parameters in {raw_query}"
    matches = expected.get("queryMatches", {})
    if set(query) != set(expected["query"]) | set(matches):
        return f"query keys {sorted(query)} != {sorted(set(expected['query']) | set(matches))}"
    for name, value in expected["query"].items():
        if query[name] != value:
            return f"query {name}={query[name]!r} != {value!r}"
    for name, pattern in matches.items():
        if not re.search(pattern, query[name]):
            return f"query {name}={query[name]!r} does not match {pattern}"

    for name, value in expected.get("headers", {}).items():
        seen = headers.get(name)
        if name.lower() == "content-type" and seen is not None:
            seen = seen.split(";")[0].strip()
        if seen != value:
            return f"header {name}={seen!r} != {value!r}"
    for name, pattern in expected.get("headersMatch", {}).items():
        seen = headers.get(name)
        if seen is None or not re.search(pattern, seen):
            return f"header {name}={seen!r} does not match {pattern}"

    if "body" in expected:
        try:
            parsed = json.loads(body.decode("utf-8"))
        except ValueError:
            return f"body is not JSON: {body!r}"
        if not same(parsed, expected["body"]):
            return f"body {parsed!r} != {expected['body']!r}"
    else:
        if body:
            return f"unexpected body {body!r}"
        if headers.get("content-type") is not None:
            return "a request without a body sent a content-type"
    return None


class MockServer:
    """One case at a time: arm it, let the SDK call it, then read how many requests it saw and why any failed."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._armed: dict[str, Any] | None = None
        self._count = 0
        self._mismatches: list[str] = []
        self._release = threading.Event()
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}/v1"

    def arm(self, request: dict[str, Any] | None, response: dict[str, Any] | None) -> None:
        with self._lock:
            self._armed = {"request": request, "response": response}
            self._count = 0
            self._mismatches = []
            self._release.clear()

    def finish(self) -> tuple[int, list[str]]:
        """End the case: free any held connection and return the request count and the mismatches."""
        self._release.set()
        with self._lock:
            return self._count, list(self._mismatches)

    def close(self) -> None:
        self._release.set()
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return None

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                with server._lock:
                    armed = server._armed
                    server._count += 1
                reason: str | None = "no case is armed"
                if armed is not None:
                    expected = armed["request"]
                    reason = (
                        "this case expects no request"
                        if expected is None
                        else mismatch_reason(expected, self.command, self.path, self.headers, body)
                    )
                if reason is not None:
                    with server._lock:
                        server._mismatches.append(reason)
                    self._send(599, {}, json.dumps({"mismatch": reason}).encode())
                    return
                assert armed is not None
                response = armed["response"]
                behavior = response.get("behavior")
                if behavior == "hang":
                    server._release.wait(HANG_SECONDS)
                    self.close_connection = True
                elif behavior == "closeConnection":
                    self.close_connection = True
                else:
                    if "body" in response:
                        payload = json.dumps(response["body"]).encode()
                    elif "bodyText" in response:
                        payload = response["bodyText"].encode()
                    else:
                        payload = base64.b64decode(response["bodyBase64"])
                    self._send(response["status"], response.get("headers", {}), payload)

            def _send(self, status: int, headers: dict[str, str], payload: bytes) -> None:
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

        return Handler
