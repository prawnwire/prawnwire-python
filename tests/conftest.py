from __future__ import annotations

from collections.abc import Iterator

import pytest
from mock_server import MockServer


@pytest.fixture(scope="session")
def mock_server() -> Iterator[MockServer]:
    server = MockServer()
    yield server
    server.close()


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PRAWNWIRE_API_KEY", raising=False)
