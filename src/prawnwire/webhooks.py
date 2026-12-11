"""Verifying the signature of a webhook Prawnwire sends to your endpoint."""

from __future__ import annotations

import hashlib
import hmac
import re
import time

_INTEGER = re.compile(r"[0-9]+")
_HEX = re.compile(r"(?:[0-9a-fA-F]{2})+")


def verify_webhook_signature(
    payload: str | bytes,
    header: str,
    secret: str,
    tolerance_seconds: int = 300,
    now: int | None = None,
) -> bool:
    """Check the ``Prawnwire-Signature`` header of a delivery. Returns ``True`` only for a genuine, fresh one.

    Args:
        payload: The request body exactly as received, before any JSON parsing. Text is taken as UTF-8.
        header: The value of the ``Prawnwire-Signature`` header: ``t=<unix seconds>,v1=<hex>``.
        secret: The endpoint secret, ``whsec_...``, as returned when the endpoint was created.
        tolerance_seconds: How far the signed time may be from now, either way. A signature exactly this
            old is still accepted.
        now: The current Unix time in seconds. Defaults to the clock; set it in tests.

    A malformed header, a wrong signature and an expired one all return ``False``. Nothing is raised and
    nothing goes over the network.
    """
    if not isinstance(header, str):
        return False
    parts: dict[str, str] = {}
    for part in header.split(","):
        name, separator, value = part.partition("=")
        if separator:
            parts.setdefault(name.strip(), value.strip())
    timestamp, signature = parts.get("t", ""), parts.get("v1", "")
    if not _INTEGER.fullmatch(timestamp) or not _HEX.fullmatch(signature):
        return False
    if abs((int(time.time()) if now is None else now) - int(timestamp)) > tolerance_seconds:
        return False
    body = payload.encode("utf-8") if isinstance(payload, str) else payload
    expected = hmac.new(secret.encode("utf-8"), f"{timestamp}.".encode() + body, hashlib.sha256).digest()
    return hmac.compare_digest(expected, bytes.fromhex(signature))
