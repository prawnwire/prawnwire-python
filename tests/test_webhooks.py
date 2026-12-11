from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from prawnwire import verify_webhook_signature

VECTORS: list[dict[str, Any]] = json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))[
    "webhookSignatureCases"
]
VERIFIED: set[str] = set()


@pytest.mark.parametrize("vector", VECTORS, ids=[v["id"] for v in VECTORS])
def test_vector(vector: dict[str, Any]) -> None:
    valid = verify_webhook_signature(
        vector["payload"],
        vector["header"],
        vector["secret"],
        tolerance_seconds=vector["toleranceSeconds"],
        now=vector["now"],
    )
    assert valid is vector["valid"], vector["description"]
    # The same bytes give the same answer as text.
    as_bytes = verify_webhook_signature(
        vector["payload"].encode("utf-8"),
        vector["header"],
        vector["secret"],
        tolerance_seconds=vector["toleranceSeconds"],
        now=vector["now"],
    )
    assert as_bytes is vector["valid"]
    VERIFIED.add(vector["id"])


def test_zz_every_vector_ran() -> None:
    assert len(VERIFIED) == len(VECTORS) == len({v["id"] for v in VECTORS})
