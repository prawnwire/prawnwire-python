"""What each operation sends and how its answer becomes a result. Pure functions, no I/O.

``Call`` is the description of one request. The sync and async clients both run it, so the wire format
lives here once.
"""

from __future__ import annotations

import base64
import keyword
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Generic, TypeVar, cast
from urllib.parse import quote, urlencode

from . import types as t

T = TypeVar("T")


@dataclass(frozen=True)
class Call(Generic[T]):
    """One request and the function that turns the decoded JSON answer into the result."""

    method: str
    path: str
    parse: Callable[[Any], T]
    query: dict[str, str] | None = None
    #: ``None`` sends no body at all. An empty dict sends ``{}``.
    body: Any = None
    headers: dict[str, str] | None = None


# --- Encoding the request -----------------------------------------------------------------------------------


def segment(value: str) -> str:
    """One path segment: every byte but ``A-Z a-z 0-9 - _ . ~`` becomes ``%XX``."""
    return quote(value, safe="")


def mailbox_path(address: str) -> str:
    return f"/agent-mailboxes/{segment(address)}"


def encode_query(query: Mapping[str, str]) -> str:
    return urlencode(query, quote_via=quote, safe="")


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _date(value: t.DateTimeInput) -> str:
    return _utc(value) if isinstance(value, datetime) else value


def _query(params: Mapping[str, str | int | datetime | None]) -> dict[str, str]:
    """The parameters the caller set, as strings. Dates become UTC ISO 8601."""
    out: dict[str, str] = {}
    for name, value in params.items():
        if value is None:
            continue
        out[name] = _utc(value) if isinstance(value, datetime) else str(value)
    return out


def query(params: Mapping[str, str | int | datetime | None]) -> dict[str, str]:
    """The query (or header) parameters the caller set, under their wire names."""
    return _query(params)


def only(params: Mapping[str, Any]) -> dict[str, Any]:
    """A body of the arguments the caller gave. ``UNSET`` is left out; ``None`` is sent as ``null``."""
    return {name: value for name, value in params.items() if not isinstance(value, t.Unset)}


def maybe(params: Mapping[str, Any]) -> dict[str, Any] | None:
    """Like :func:`only`, but no body at all when the caller gave nothing."""
    return only(params) or None


def generic(
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    body: Any = None,
) -> Call[Any]:
    """A call under the shared naming rules: snake_case in, snake_case out, a lone ``data`` unwrapped."""
    return Call(method, path, _generic, query=query or None, body=body, headers=headers or None)


def _set(params: Mapping[str, Any]) -> dict[str, Any]:
    """The entries whose value is not ``None``: an argument the caller left out is not sent."""
    return {name: value for name, value in params.items() if value is not None}


def _joined(recipients: t.Recipients) -> str:
    return recipients if isinstance(recipients, str) else ", ".join(recipients)


def _headers_to_wire(headers: t.HeadersInput) -> list[dict[str, str]]:
    if isinstance(headers, Mapping):
        return [{"Name": name, "Value": value} for name, value in headers.items()]
    out: list[dict[str, str]] = []
    for header in headers:
        if isinstance(header, Mapping):
            out.append({"Name": header["name"], "Value": header["value"]})
        else:
            name, value = header
            out.append({"Name": name, "Value": value})
    return out


def _attachment_to_wire(attachment: t.Attachment) -> dict[str, str]:
    content = attachment["content"]
    wire = {
        "Name": attachment["filename"],
        "Content": content if isinstance(content, str) else base64.b64encode(content).decode("ascii"),
    }
    if "content_type" in attachment:
        wire["ContentType"] = attachment["content_type"]
    if "content_id" in attachment:
        wire["ContentID"] = attachment["content_id"]
    return wire


def _message_to_wire(message: Mapping[str, Any], fields: Sequence[tuple[str, str]]) -> dict[str, Any]:
    wire: dict[str, Any] = {"From": message["from_"], "To": _joined(message["to"])}
    for key, name in (("cc", "Cc"), ("bcc", "Bcc"), ("reply_to", "ReplyTo")):
        if key in message:
            wire[name] = _joined(message[key])
    for key, name in fields:
        if key in message:
            wire[name] = message[key]
    if "headers" in message:
        wire["Headers"] = _headers_to_wire(message["headers"])
    if "attachments" in message:
        wire["Attachments"] = [_attachment_to_wire(a) for a in message["attachments"]]
    return wire


def message_to_wire(typed_message: t.EmailMessage) -> dict[str, Any]:
    return _message_to_wire(
        typed_message,
        (
            ("subject", "Subject"),
            ("html", "HtmlBody"),
            ("text", "TextBody"),
            ("tag", "Tag"),
            ("metadata", "Metadata"),
            ("track_opens", "TrackOpens"),
            ("message_stream", "MessageStream"),
        ),
    )


def template_message_to_wire(typed_message: t.TemplateMessage) -> dict[str, Any]:
    return _message_to_wire(
        typed_message,
        (
            ("template_id", "TemplateId"),
            ("template_alias", "TemplateAlias"),
            ("template_model", "TemplateModel"),
            ("tag", "Tag"),
            ("metadata", "Metadata"),
            ("message_stream", "MessageStream"),
            ("inline_css", "InlineCss"),
            ("add_to_contacts", "AddToContacts"),
        ),
    )


def _agent_recipients(recipients: t.AgentRecipients) -> list[Any]:
    items = [recipients] if isinstance(recipients, (str, Mapping)) else recipients
    return [r if isinstance(r, str) else {"name": r.get("name"), "address": r["address"]} for r in items]


# --- Decoding the answer ------------------------------------------------------------------------------------

#: Keys whose value is the caller's own data. Their keys are never renamed.
_USER_DATA = frozenset(
    {
        "Metadata",
        "metadata",
        "fields",
        "properties",
        "TemplateModel",
        "TestRenderModel",
        "SuggestedTemplateModel",
        "blocks",
        "trigger",
        "config",
        "scope",
        "criteria",
        "rule",
        "style",
        "list_blocks",
        "all_blocks",
        "goal",
        "lanes",
        "steps",
        "lists",
        "event",
        "email",
    }
)


def snake_key(key: str) -> str:
    """``MessageID`` -> ``message_id``, ``next_cursor`` -> ``next_cursor``, ``from`` -> ``from_``."""
    if len(key) > 2 and key.endswith("ID"):
        key = f"{key[:-2]}Id"
    key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).lower()
    return f"{key}_" if keyword.iskeyword(key) else key


def convert(value: Any) -> Any:
    """Rename every key of a decoded answer to snake_case, leaving metadata and contact fields alone."""
    if isinstance(value, dict):
        return {snake_key(k): (v if k in _USER_DATA else convert(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [convert(v) for v in value]
    return value


def _plain(wire: Any) -> Any:
    return convert(wire)


def _data(wire: Any) -> Any:
    return convert(wire["data"])


def _generic(wire: Any) -> Any:
    """The answer with snake_case keys. A body with ``data`` and nothing else is that ``data``."""
    if isinstance(wire, dict) and list(wire) == ["data"]:
        return convert(wire["data"])
    return convert(wire)


def _paged(wire: Any, items: str) -> Any:
    """``{"data": [...], "next_cursor": ...}`` -> ``{items: [...], "next_cursor": ...}``."""
    return {items: convert(wire["data"]), "next_cursor": wire.get("next_cursor")}


def _batch(wire: Any) -> Any:
    items = convert(wire)
    for item, original in zip(items, wire):
        item["ok"] = original["ErrorCode"] == 0
    return items


def _email_details(wire: Any) -> Any:
    details = convert({k: v for k, v in wire.items() if k != "MessageEvents"})
    details["events"] = [
        {
            "recipient": event["Recipient"],
            "type": event["Type"],
            "received_at": event["ReceivedAt"],
            "details": (event.get("Details") or {}).get("Summary"),
        }
        for event in wire["MessageEvents"]
    ]
    return details


def _contact_list(wire: Any) -> Any:
    return {"contacts": convert(wire["data"]), "total": wire.get("total")}


def _contact_upsert(wire: Any) -> Any:
    return {"created": wire["created"], "contact": convert(wire["data"])}


def _plans(wire: Any) -> Any:
    out = convert({k: v for k, v in wire.items() if k != "data"})
    out["plans"] = convert(wire["data"])
    return out


def _nothing(_wire: Any) -> None:
    return None


# --- Operations ---------------------------------------------------------------------------------------------


def me() -> Call[t.Me]:
    return Call("GET", "/me", _plain)


def list_plans() -> Call[t.PlanCatalog]:
    return Call("GET", "/plans", _plans)


def list_domains() -> Call[list[t.Domain]]:
    return Call("GET", "/domains", _data)


def list_members() -> Call[list[t.Member]]:
    return Call("GET", "/members", _data)


def send_email(
    *,
    from_: str,
    to: t.Recipients,
    cc: t.Recipients | None,
    bcc: t.Recipients | None,
    reply_to: t.Recipients | None,
    subject: str | None,
    html: str | None,
    text: str | None,
    headers: t.HeadersInput | None,
    tag: str | None,
    metadata: Mapping[str, str] | None,
    attachments: Sequence[t.Attachment] | None,
    track_opens: bool | None,
    message_stream: str | None,
) -> Call[t.SendResult]:
    message = _set(
        {
            "from_": from_,
            "to": to,
            "cc": cc,
            "bcc": bcc,
            "reply_to": reply_to,
            "subject": subject,
            "html": html,
            "text": text,
            "headers": headers,
            "tag": tag,
            "metadata": metadata,
            "attachments": attachments,
            "track_opens": track_opens,
            "message_stream": message_stream,
        }
    )
    return Call("POST", "/email", _plain, body=message_to_wire(cast("t.EmailMessage", message)))


def send_with_template(message: t.TemplateMessage) -> Call[t.SendResult]:
    return Call("POST", "/email/withTemplate", _plain, body=template_message_to_wire(message))


def send_batch_with_templates(messages: Sequence[t.TemplateMessage]) -> Call[list[t.BatchResult]]:
    return Call(
        "POST",
        "/email/batchWithTemplates",
        _batch,
        body={"Messages": [template_message_to_wire(m) for m in messages]},
    )


def send_batch(messages: Sequence[t.EmailMessage]) -> Call[list[t.BatchResult]]:
    return Call(
        "POST",
        "/email/batch",
        _batch,
        body=[message_to_wire(m) for m in messages],
    )


def list_emails(
    *,
    count: int | None,
    offset: int | None,
    status: str | None,
    recipient: str | None,
    from_email: str | None,
    tag: str | None,
    subject: str | None,
    from_date: t.DateTimeInput | None,
    to_date: t.DateTimeInput | None,
    message_stream: str | None,
) -> Call[t.EmailList]:
    query = _query(
        {
            "count": count,
            "offset": offset,
            "status": status,
            "recipient": recipient,
            "fromemail": from_email,
            "tag": tag,
            "subject": subject,
            "fromdate": None if from_date is None else _date(from_date),
            "todate": None if to_date is None else _date(to_date),
            "messagestream": message_stream,
        }
    )
    return Call("GET", "/messages/outbound", _plain, query=query)


def get_email(id: str) -> Call[t.EmailDetails]:
    return Call("GET", f"/messages/outbound/{segment(id)}/details", _email_details)


_SUPPRESSIONS = "/message-streams/outbound/suppressions"


def list_suppressions(
    *,
    reason: str | None,
    origin: str | None,
    from_date: t.DateTimeInput | None,
    to_date: t.DateTimeInput | None,
    email_address: str | None,
) -> Call[list[t.Suppression]]:
    query = _query(
        {
            "SuppressionReason": reason,
            "Origin": origin,
            "fromdate": None if from_date is None else _date(from_date),
            "todate": None if to_date is None else _date(to_date),
            "EmailAddress": email_address,
        }
    )
    return Call("GET", f"{_SUPPRESSIONS}/dump", lambda wire: convert(wire["Suppressions"]), query=query)


def _suppression_body(addresses: str | Sequence[str]) -> dict[str, Any]:
    items = [addresses] if isinstance(addresses, str) else addresses
    return {"Suppressions": [{"EmailAddress": address} for address in items]}


def create_suppressions(addresses: str | Sequence[str]) -> Call[list[t.SuppressionResult]]:
    return Call(
        "POST",
        _SUPPRESSIONS,
        lambda wire: convert(wire["Suppressions"]),
        body=_suppression_body(addresses),
    )


def delete_suppressions(addresses: str | Sequence[str]) -> Call[list[t.SuppressionResult]]:
    return Call(
        "POST",
        f"{_SUPPRESSIONS}/delete",
        lambda wire: convert(wire["Suppressions"]),
        body=_suppression_body(addresses),
    )


def upsert_contact(
    *,
    email: str | None,
    user_id: str | None,
    name: str | t.Unset | None,
    language: str | t.Unset | None,
    subscribed: bool | None,
    fields: Mapping[str, str | int | float | None] | None,
    tags: Sequence[str] | None,
    lists: Sequence[str] | None,
    consent_statement: str | None,
) -> Call[t.ContactUpsert]:
    body = _set(
        {
            "email": email,
            "user_id": user_id,
            "fields": fields,
            "tags": tags,
            "lists": lists,
            "consent_statement": consent_statement,
            "subscribed": subscribed,
        }
    )
    if not isinstance(name, t.Unset):
        body["name"] = name
    if not isinstance(language, t.Unset):
        body["language"] = language
    return Call("POST", "/contacts", _contact_upsert, body=body)


def list_contacts(
    *,
    email: str | None,
    user_id: str | None,
    limit: int | None,
    offset: int | None,
    status: str | None,
    tag: str | None,
) -> Call[t.ContactList]:
    query = _query({"email": email, "user_id": user_id, "limit": limit, "offset": offset, "status": status, "tag": tag})
    return Call("GET", "/contacts", _contact_list, query=query)


def recent_contacts(*, event: str, limit: int | None) -> Call[list[t.Contact]]:
    return Call("GET", "/contacts/recent", _data, query=_query({"event": event, "limit": limit}))


def get_contact(contact_id: str) -> Call[t.Contact]:
    return Call("GET", f"/contacts/{segment(contact_id)}", _data)


def add_contact_tag(*, email: str | None, user_id: str | None, tag: str) -> Call[t.Contact]:
    return Call("POST", "/contacts/tags", _data, body=_set({"email": email, "user_id": user_id, "tag": tag}))


def remove_contact_tag(*, email: str | None, user_id: str | None, tag: str) -> Call[t.Contact]:
    return Call("POST", "/contacts/tags/remove", _data, body=_set({"email": email, "user_id": user_id, "tag": tag}))


def list_lists() -> Call[list[t.MailingList]]:
    return Call("GET", "/lists", _data)


def list_fields() -> Call[list[t.ContactField]]:
    return Call("GET", "/fields", _data)


def list_tags() -> Call[list[t.ContactTag]]:
    return Call("GET", "/tags", _data)


def create_hook(*, event: str, target_url: str) -> Call[t.Hook]:
    return Call("POST", "/hooks", _data, body={"event": event, "target_url": target_url})


def delete_hook(hook_id: str) -> Call[None]:
    return Call("DELETE", f"/hooks/{segment(hook_id)}", _nothing)


def create_agent_mailbox(
    *,
    local_part: str,
    domain: str,
    name: str,
    kind: str,
    expires_in: int | None,
    mailbox_key: t.MailboxKeyRequest | None,
) -> Call[t.CreatedAgentMailbox]:
    body = _set(
        {
            "local_part": local_part,
            "domain": domain,
            "name": name,
            "kind": kind,
            "expires_in": expires_in,
            "mailbox_key": None if mailbox_key is None else _set(mailbox_key),
        }
    )
    return Call("POST", "/agent-mailboxes", _plain, body=body)


def list_agent_mailboxes(*, limit: int | None, cursor: str | None) -> Call[t.AgentMailboxList]:
    return Call(
        "GET",
        "/agent-mailboxes",
        lambda wire: _paged(wire, "mailboxes"),
        query=_query({"limit": limit, "cursor": cursor}),
    )


def get_agent_mailbox(address: str) -> Call[t.AgentMailbox]:
    return Call("GET", mailbox_path(address), _plain)


def update_agent_mailbox(address: str, *, name: str | None, expires_in: int | None) -> Call[t.AgentMailbox]:
    return Call("PATCH", mailbox_path(address), _plain, body=_set({"name": name, "expires_in": expires_in}))


def delete_agent_mailbox(address: str) -> Call[t.AgentMailbox]:
    return Call("DELETE", mailbox_path(address), _plain)


def create_mailbox_key(address: str, *, access: str | None, days: int | None, name: str | None) -> Call[t.MailboxKey]:
    return Call(
        "POST",
        f"{mailbox_path(address)}/keys",
        _plain,
        body=_set({"access": access, "days": days, "name": name}),
    )


def get_agent_policy(address: str) -> Call[t.AgentPolicy]:
    return Call("GET", f"{mailbox_path(address)}/policy", _plain)


def update_agent_policy(
    address: str,
    *,
    send_daily_cap: int | None,
    thread_reply_cap: int | None,
    reply_to_automated: bool | None,
    paused: bool | None,
) -> Call[t.AgentPolicy]:
    body = _set(
        {
            "send_daily_cap": send_daily_cap,
            "thread_reply_cap": thread_reply_cap,
            "reply_to_automated": reply_to_automated,
            "paused": paused,
        }
    )
    return Call("PATCH", f"{mailbox_path(address)}/policy", _plain, body=body)


def replace_agent_rules(
    address: str, *, inbound: t.RuleListInput | None, outbound: t.RuleListInput | None
) -> Call[t.AgentPolicy]:
    body = {side: _set(rules) for side, rules in (("inbound", inbound), ("outbound", outbound)) if rules is not None}
    return Call("PUT", f"{mailbox_path(address)}/rules", _plain, body=body)


def list_agent_messages(
    address: str,
    *,
    since: t.DateTimeInput | None,
    to: str | None,
    from_: str | None,
    subject: str | None,
    limit: int | None,
    cursor: str | None,
) -> Call[t.AgentMessageList]:
    query = _query(
        {
            "since": None if since is None else _date(since),
            "to": to,
            "from": from_,
            "subject": subject,
            "limit": limit,
            "cursor": cursor,
        }
    )
    return Call("GET", f"{mailbox_path(address)}/messages", lambda wire: _paged(wire, "messages"), query=query)


def get_agent_message(address: str, id: str) -> Call[t.AgentMessage]:
    return Call("GET", f"{mailbox_path(address)}/messages/{segment(id)}", _plain)


def send_agent_message(
    address: str,
    *,
    to: t.AgentRecipients | None,
    cc: t.AgentRecipients | None,
    bcc: t.AgentRecipients | None,
    subject: str | None,
    text: str | None,
    html: str | None,
    reply_to_message_id: str | None,
) -> Call[t.AgentSendResult]:
    body = _set(
        {
            "to": None if to is None else _agent_recipients(to),
            "cc": None if cc is None else _agent_recipients(cc),
            "bcc": None if bcc is None else _agent_recipients(bcc),
            "subject": subject,
            "text": text,
            "html": html,
            "reply_to": reply_to_message_id,
        }
    )
    return Call("POST", f"{mailbox_path(address)}/messages", _plain, body=body)


def attachment_path(address: str, id: str, attachment_id: str) -> str:
    return f"{mailbox_path(address)}/messages/{segment(id)}/attachments/{segment(attachment_id)}"


def move_agent_message(address: str, id: str, folder: str) -> Call[t.AgentMoved]:
    return Call("POST", f"{mailbox_path(address)}/messages/{segment(id)}/move", _plain, body={"folder": folder})


def label_agent_message(
    address: str, id: str, *, add: Sequence[str] | None, remove: Sequence[str] | None
) -> Call[t.AgentLabelled]:
    return Call(
        "POST",
        f"{mailbox_path(address)}/messages/{segment(id)}/labels",
        _plain,
        body=_set({"add": add, "remove": remove}),
    )


def list_agent_threads(address: str, *, limit: int | None, cursor: str | None) -> Call[t.AgentThreadList]:
    return Call(
        "GET",
        f"{mailbox_path(address)}/threads",
        lambda wire: _paged(wire, "threads"),
        query=_query({"limit": limit, "cursor": cursor}),
    )


def get_agent_thread(address: str, thread_id: str) -> Call[t.AgentThread]:
    return Call("GET", f"{mailbox_path(address)}/threads/{segment(thread_id)}", _plain)


def create_agent_webhook(
    *, url: str, events: Sequence[str], description: str | None
) -> Call[t.CreatedAgentWebhookEndpoint]:
    body = _set({"url": url, "events": events, "description": description})
    return Call("POST", "/agent-webhooks", _plain, body=body)


def list_agent_webhooks() -> Call[list[t.AgentWebhookEndpoint]]:
    return Call("GET", "/agent-webhooks", _data)


def get_agent_webhook(id: str) -> Call[t.AgentWebhookEndpoint]:
    return Call("GET", f"/agent-webhooks/{segment(id)}", _plain)


def delete_agent_webhook(id: str) -> Call[None]:
    return Call("DELETE", f"/agent-webhooks/{segment(id)}", _nothing)


def list_webhook_deliveries(id: str, *, limit: int | None, offset: int | None) -> Call[t.WebhookDeliveryList]:
    return Call(
        "GET",
        f"/agent-webhooks/{segment(id)}/deliveries",
        lambda wire: {"deliveries": convert(wire["data"]), "total": wire["total"]},
        query=_query({"limit": limit, "offset": offset}),
    )


def test_agent_webhook(id: str) -> Call[t.WebhookDelivery]:
    return Call("POST", f"/agent-webhooks/{segment(id)}/test", _plain)


def resend_webhook_delivery(id: str, delivery_id: str) -> Call[t.WebhookDelivery]:
    return Call("POST", f"/agent-webhooks/{segment(id)}/deliveries/{segment(delivery_id)}/resend", _plain)
