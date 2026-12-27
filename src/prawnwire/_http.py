"""The parts of a round trip that do not depend on sync or async I/O."""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar
from urllib.parse import unquote

from . import _calls
from ._version import __version__
from .errors import PrawnwireError
from .types import AttachmentDownload

DEFAULT_BASE_URL = "https://api.prawnwire.com/v1"
DEFAULT_TIMEOUT = 30.0
USER_AGENT = f"prawnwire-python/{__version__}"

T = TypeVar("T")


@dataclass(frozen=True)
class Config:
    api_key: str = field(repr=False)
    base_url: str
    #: Seconds for the whole exchange, or ``None`` for no timeout.
    timeout: float | None


def resolve_config(api_key: str | None, base_url: str, timeout: float) -> Config:
    key = (api_key if api_key is not None else os.environ.get("PRAWNWIRE_API_KEY", "")).strip()
    if not key:
        raise PrawnwireError(
            status=0,
            code="missing_api_key",
            message=("No API key. Pass one to Prawnwire(api_key) or set the PRAWNWIRE_API_KEY environment variable."),
        )
    return Config(api_key=key, base_url=base_url.rstrip("/"), timeout=timeout if timeout > 0 else None)


@dataclass(frozen=True)
class Prepared:
    method: str
    url: str
    headers: dict[str, str] = field(repr=False)
    content: bytes | None


def prepare(config: Config, call: _calls.Call[Any], *, accept: str = "application/json") -> Prepared:
    url = f"{config.base_url}{call.path}"
    if call.query:
        url = f"{url}?{_calls.encode_query(call.query)}"
    headers = {"Authorization": f"Bearer {config.api_key}", "Accept": accept, "User-Agent": USER_AGENT}
    if call.headers:
        headers.update(call.headers)
    content: bytes | None = None
    if call.body is not None:
        headers["Content-Type"] = "application/json"
        content = json.dumps(call.body, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return Prepared(call.method, url, headers, content)


def timeout_error(timeout: float) -> PrawnwireError:
    return PrawnwireError(status=0, code="timeout", message=f"The request timed out after {round(timeout * 1000)} ms.")


def network_error(cause: Exception) -> PrawnwireError:
    reason = str(cause)
    return PrawnwireError(
        status=0,
        code="network_error",
        message=f"Could not reach the Prawnwire API{': ' + reason if reason else ''}",
    )


def parse_retry_after(header: str | None) -> int | None:
    """Whole seconds from a ``Retry-After`` header: a number, or an HTTP date. Anything else is ``None``."""
    if header is None:
        return None
    value = header.strip()
    if re.fullmatch(r"[0-9]+", value):
        return int(value)
    try:
        date = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return max(0, math.ceil((date - datetime.now(timezone.utc)).total_seconds()))


def response_error(status: int, content: bytes, retry_after: str | None) -> PrawnwireError:
    """The error for a non-2xx answer: ``{ErrorCode, Message}``, ``{error: {code, message}}`` or neither."""
    code: int | str = "http_error"
    message = f"Request failed with status {status}."
    try:
        body = json.loads(content.decode("utf-8", errors="replace"))
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        error_code = body.get("ErrorCode")
        if isinstance(error_code, (int, float)) and not isinstance(error_code, bool):
            code = int(error_code)
            if isinstance(body.get("Message"), str):
                message = body["Message"]
        elif isinstance(error, dict):
            if isinstance(error.get("code"), str):
                code = error["code"]
            if isinstance(error.get("message"), str):
                message = error["message"]
    return PrawnwireError(
        status=status,
        code=code,
        message=message,
        retry_after=parse_retry_after(retry_after) if status == 429 else None,
    )


def finish(call: _calls.Call[T], status: int, headers: Mapping[str, str], content: bytes) -> T:
    """The result of an answer: the parsed result of a 2xx, else the error it is."""
    if not 200 <= status < 300:
        raise response_error(status, content, headers.get("retry-after"))
    try:
        wire = json.loads(content.decode("utf-8"))
    except ValueError as exc:  # includes UnicodeDecodeError
        raise PrawnwireError(
            status=status,
            code="invalid_response",
            message="The API answered with a body that is not valid JSON.",
        ) from exc
    try:
        return call.parse(wire)
    except (KeyError, TypeError, AttributeError) as exc:
        raise PrawnwireError(
            status=status,
            code="invalid_response",
            message="The API answered with a body of an unexpected shape.",
        ) from exc


_FILENAME_STAR = re.compile(r"filename\*\s*=\s*UTF-8''([^;]+)", re.IGNORECASE)
_FILENAME_QUOTED = re.compile(r'(?<![*\w])filename\s*=\s*"([^"]*)"', re.IGNORECASE)


def filename_from_disposition(disposition: str | None) -> str | None:
    if disposition is None:
        return None
    star = _FILENAME_STAR.search(disposition)
    if star:
        return unquote(star.group(1).strip())
    quoted = _FILENAME_QUOTED.search(disposition)
    return quoted.group(1) if quoted else None


def finish_download(status: int, headers: Mapping[str, str], content: bytes) -> AttachmentDownload:
    """The bytes of a 2xx answer. A refusal is still the API's JSON error."""
    if not 200 <= status < 300:
        raise response_error(status, content, headers.get("retry-after"))
    return {
        "content": content,
        "content_type": headers.get("content-type"),
        "filename": filename_from_disposition(headers.get("content-disposition")),
    }
