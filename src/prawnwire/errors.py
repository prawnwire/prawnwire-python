from __future__ import annotations


class PrawnwireError(Exception):
    """Every failure of the client: an API refusal, a network failure, a timeout or a bad answer.

    Attributes:
        status: The HTTP status, or ``0`` when no HTTP response arrived or the request was never sent.
        code: The API's code: the integer ``ErrorCode`` of the email routes (``300``, ``406``, ``701``...)
            or the string code of the other routes (``"not_found"``, ``"daily_cap"``...). The client's own
            codes are strings: ``"missing_api_key"``, ``"network_error"``, ``"timeout"``,
            ``"invalid_response"`` and ``"http_error"`` (an answer that is not the API's JSON).
        message: A human readable message.
        retry_after: Seconds to wait, from ``Retry-After`` on an HTTP 429, else ``None``.

    The underlying exception of a ``network_error`` or ``timeout`` is ``__cause__``.
    """

    def __init__(self, *, status: int, code: int | str, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after

    def __str__(self) -> str:
        return self.message

    def __repr__(self) -> str:
        return (
            f"PrawnwireError(status={self.status!r}, code={self.code!r}, message={self.message!r}, "
            f"retry_after={self.retry_after!r})"
        )
