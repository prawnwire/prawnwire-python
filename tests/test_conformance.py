"""Runs every case of cases.json against a real local HTTP server, with the sync and the async client."""

from __future__ import annotations

import asyncio
import base64
import json
import keyword
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from mock_server import MockServer, same

from prawnwire import AsyncPrawnwire, Prawnwire, PrawnwireError

FILE = json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = FILE["cases"]
CONSTANTS: dict[str, Any] = FILE["constants"]
MODES = ("sync", "async")

#: The shared missing-key message names the Node constructor (`new Prawnwire(apiKey)`). This SDK words it its own way.
OWN_MESSAGES = {
    "No API key. Pass one to new Prawnwire(apiKey) or set the PRAWNWIRE_API_KEY environment variable.": (
        "No API key. Pass one to Prawnwire(api_key) or set the PRAWNWIRE_API_KEY environment variable."
    )
}

#: Positional arguments of each operation, after which every other input is a keyword argument.
POSITIONAL: dict[str, tuple[str, ...]] = {
    "emails.get": ("id",),
    "emails.sendBatch": ("messages",),
    "suppressions.create": ("addresses",),
    "suppressions.delete": ("addresses",),
    "contacts.get": ("contact_id",),
    "hooks.delete": ("hook_id",),
    "agentMailboxes.get": ("address",),
    "agentMailboxes.delete": ("address",),
    "agentMailboxes.update": ("address",),
    "agentMailboxes.createKey": ("address",),
    "agentMailboxes.getPolicy": ("address",),
    "agentMailboxes.updatePolicy": ("address",),
    "agentMailboxes.replaceRules": ("address",),
    "agentMailboxes.messages.list": ("address",),
    "agentMailboxes.messages.get": ("address", "id"),
    "agentMailboxes.messages.send": ("address",),
    "agentMailboxes.messages.downloadAttachment": ("address", "id", "attachment_id"),
    "agentMailboxes.messages.move": ("address", "id", "folder"),
    "agentMailboxes.messages.setLabels": ("address", "id"),
    "agentMailboxes.threads.list": ("address",),
    "agentMailboxes.threads.get": ("address", "thread_id"),
    "agentWebhooks.get": ("id",),
    "agentWebhooks.delete": ("id",),
    "agentWebhooks.deliveries": ("id",),
    "agentWebhooks.test": ("id",),
    "agentWebhooks.resend": ("id", "delivery_id"),
}

#: Operations whose neutral input groups some keyword arguments in an object this SDK takes flat.
FLATTENED = {
    "agentMailboxes.update": "changes",
    "agentMailboxes.createKey": "options",
    "agentMailboxes.updatePolicy": "changes",
    "agentMailboxes.replaceRules": "rules",
    "agentMailboxes.messages.setLabels": "changes",
}

#: Objects holding the caller's own data: their keys are never renamed.
USER_DATA = {
    "metadata",
    "fields",
    "headers",
    "properties",
    "templateModel",
    "testRenderModel",
    "suggestedTemplateModel",
    "blocks",
    "trigger",
    "config",
    "scope",
    "criteria",
    "rule",
    "style",
    "listBlocks",
    "allBlocks",
    "goal",
    "lanes",
    "steps",
    "lists",
    "event",
    "email",
}

#: The batch operations take their one array argument itself.
BATCH_KEYS = ("contacts", "events", "messages")

EXECUTED: dict[str, set[str]] = {mode: set() for mode in MODES}


def snake(name: str) -> str:
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()
    return f"{name}_" if keyword.iskeyword(name) else name


def camel(name: str) -> str:
    first, *rest = name.rstrip("_").split("_")
    return first + "".join(part[:1].upper() + part[1:] for part in rest)


def to_python(value: Any) -> Any:
    """A neutral input value as Python: snake_case keys, real bytes and datetimes."""
    if isinstance(value, dict):
        if "$bytesBase64" in value:
            return base64.b64decode(value["$bytesBase64"])
        if "$datetime" in value:
            return datetime.fromisoformat(value["$datetime"].replace("Z", "+00:00"))
        return {snake(k): (v if k in USER_DATA else to_python(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [to_python(v) for v in value]
    return value


def to_neutral(value: Any) -> Any:
    """An SDK result as neutral JSON: camelCase keys, metadata and contact fields untouched."""
    if isinstance(value, dict):
        return {camel(k): (v if camel(k) in USER_DATA else to_neutral(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [to_neutral(v) for v in value]
    return value


def arguments(case: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
    operation = case["operation"]
    inputs = to_python(case["input"])
    flattened = FLATTENED.get(operation)
    if flattened and flattened in inputs:
        inputs.update(inputs.pop(flattened))
    names = [snake(name) for name in case["pathParams"]] if "pathParams" in case else POSITIONAL.get(operation, ())
    positional = [inputs.pop(name) for name in names]
    if "pathParams" in case and len(inputs) == 1 and next(iter(inputs)) in BATCH_KEYS:
        positional.append(inputs.pop(next(iter(inputs))))
    return positional, inputs


def constructor_arguments(case: dict[str, Any], base_url: str) -> tuple[list[Any], dict[str, Any]]:
    config = case.get("client", {})
    key = config["apiKey"] if "apiKey" in config else CONSTANTS["apiKey"]
    options: dict[str, Any] = {"base_url": config.get("baseUrl", "{MOCK_BASE}").replace("{MOCK_BASE}", base_url)}
    if "timeoutMs" in config:
        options["timeout"] = config["timeoutMs"] / 1000
    return [key], options


def neutral_outcome(operation: str, result: Any) -> Any:
    if operation == "agentMailboxes.messages.downloadAttachment":
        return {
            "contentBase64": base64.b64encode(result["content"]).decode("ascii"),
            "contentType": result["content_type"],
            "filename": result["filename"],
        }
    return to_neutral(result)


def resolve(client: Any, operation: str) -> Any:
    target = client
    for part in operation.split("."):
        target = getattr(target, snake(part))
    return target


def run_sync(case: dict[str, Any], base_url: str) -> Any:
    args, options = constructor_arguments(case, base_url)
    with Prawnwire(*args, **options) as client:
        if case["operation"] == "client.construct":
            return None
        positional, keywords = arguments(case)
        return resolve(client, case["operation"])(*positional, **keywords)


def run_async(case: dict[str, Any], base_url: str) -> Any:
    async def go() -> Any:
        args, options = constructor_arguments(case, base_url)
        async with AsyncPrawnwire(*args, **options) as client:
            if case["operation"] == "client.construct":
                return None
            positional, keywords = arguments(case)
            return await resolve(client, case["operation"])(*positional, **keywords)

    return asyncio.run(go())


def check_error(case: dict[str, Any], error: PrawnwireError) -> None:
    expected = case["expect"]["error"]
    assert error.status == expected["status"]
    assert same(error.code, expected["code"]), f"code {error.code!r} != {expected['code']!r}"
    message = OWN_MESSAGES.get(expected["message"], expected["message"])
    if expected.get("messageExact") is False:
        assert error.message.startswith(message), error.message
    else:
        assert error.message == message
    assert error.retry_after == expected["retryAfter"]
    assert str(error) == error.message


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
@pytest.mark.parametrize("mode", MODES)
def test_case(mode: str, case: dict[str, Any], mock_server: MockServer, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in case.get("client", {}).get("env", {}).items():
        monkeypatch.setenv(name, value)
    mock_server.arm(case["request"], case["response"])
    result: Any = None
    error: PrawnwireError | None = None
    try:
        result = (run_sync if mode == "sync" else run_async)(case, mock_server.base_url)
    except PrawnwireError as caught:
        error = caught
    finally:
        count, mismatches = mock_server.finish()

    assert not mismatches, f"{case['description']}: {mismatches}"
    expect = case["expect"]
    default_count = 0 if case["operation"] == "client.construct" else 1
    assert count == expect.get("requestCount", default_count)

    if "error" in expect:
        assert error is not None, f"{case['description']}: expected an error, got {result!r}"
        check_error(case, error)
    else:
        assert error is None, f"{case['description']}: unexpected {error!r}"
        outcome = neutral_outcome(case["operation"], result)
        assert same(outcome, expect["result"]), f"{case['description']}: {outcome!r} != {expect['result']!r}"
        for key in expect.get("absentKeys", []):
            assert key not in outcome
    EXECUTED[mode].add(case["id"])


def test_zz_every_case_ran() -> None:
    ids = [c["id"] for c in CASES]
    assert len(set(ids)) == len(ids)
    for mode in MODES:
        assert len(EXECUTED[mode]) == len(ids), f"{mode}: ran {len(EXECUTED[mode])} of {len(ids)} cases"
        assert EXECUTED[mode] == set(ids)
