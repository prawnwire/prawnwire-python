"""Typed shapes of what the client sends and returns.

Results are plain dictionaries with snake_case keys, typed as ``TypedDict``. A key the API leaves out is
left out, and a ``null`` stays ``None``. Keys the API adds later are kept at run time. Enum-like fields
(``status``, ``role``, ``folder``...) are plain ``str`` so a new value never breaks an old client.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, TypedDict, Union

# --- Request inputs -----------------------------------------------------------------------------------------

#: A date-time the client writes as ISO 8601 in UTC. A string is sent unchanged.
DateTimeInput = Union[datetime, str]

#: One or several email addresses, as ``"Ada <ada@example.com>"`` strings.
Recipients = Union[str, Sequence[str]]

#: A custom header map, or a list of ``(name, value)`` pairs or ``{"name": ..., "value": ...}`` dicts.
HeadersInput = Union[Mapping[str, str], Sequence[Union[tuple[str, str], Mapping[str, str]]]]

MessageStream = Literal["outbound", "broadcast"]
MailboxKind = Literal["kept", "throwaway"]
MailboxKeyAccess = Literal["read", "draft", "act"]
MoveFolder = Literal["inbox", "archive", "trash", "junk"]
AgentWebhookEvent = Literal[
    "agent.message.received", "agent.message.delivered", "agent.message.bounced", "agent.message.complaint"
]
RecentContactEvent = Literal["subscribed", "unsubscribed"]
ContactHookEvent = Literal[
    "subscribed",
    "unsubscribed",
    "tag_added",
    "tag_removed",
    "consent_changed",
    "status_changed",
    "sent",
    "bounced",
    "complained",
    "clicked",
    "opened",
]


class Unset(enum.Enum):
    """The type of :data:`UNSET`, which tells ``contacts.upsert`` that ``name`` was not given."""

    UNSET = 0


#: Pass nothing and the field is left out of the request. ``None`` is sent as ``null``.
UNSET = Unset.UNSET


class _AttachmentRequired(TypedDict):
    filename: str
    content: str | bytes


class Attachment(_AttachmentRequired, total=False):
    """A file to send. ``content`` is base64 text or raw bytes."""

    content_type: str
    content_id: str


class _EmailMessageRequired(TypedDict):
    from_: str
    to: Recipients


class EmailMessage(_EmailMessageRequired, total=False):
    """One message of ``emails.send_batch``. The keys are the keyword arguments of ``emails.send``."""

    cc: Recipients
    bcc: Recipients
    reply_to: Recipients
    subject: str
    html: str
    text: str
    headers: HeadersInput
    tag: str
    metadata: Mapping[str, str]
    attachments: Sequence[Attachment]
    track_opens: bool
    message_stream: MessageStream


class _TemplateMessageRequired(TypedDict):
    from_: str
    to: Recipients
    template_model: Mapping[str, Any]


class TemplateMessage(_TemplateMessageRequired, total=False):
    """One message of ``emails.send_batch_with_templates``.

    The keys are the keyword arguments of ``emails.send_with_template``.

    Give ``template_id`` or ``template_alias``. The keys of ``template_model`` are yours and are never renamed.
    """

    template_id: int
    template_alias: str
    cc: Recipients
    bcc: Recipients
    reply_to: Recipients
    headers: HeadersInput
    tag: str
    metadata: Mapping[str, str]
    attachments: Sequence[Attachment]
    message_stream: str
    inline_css: bool
    add_to_contacts: bool


class _AgentAddressInputRequired(TypedDict):
    address: str


class AgentAddressInput(_AgentAddressInputRequired, total=False):
    name: str | None


#: An agent mailbox recipient: ``"ada@example.com"`` or ``{"name": "Ada", "address": "ada@example.com"}``.
AgentRecipient = Union[str, AgentAddressInput]
AgentRecipients = Union[AgentRecipient, Sequence[AgentRecipient]]


class MailboxKeyRequest(TypedDict, total=False):
    """Ask ``agent_mailboxes.create`` for a mailbox key too. An empty dict takes the defaults."""

    access: MailboxKeyAccess
    days: int
    name: str


class RuleListInput(TypedDict, total=False):
    allow: Sequence[str]
    block: Sequence[str]


# --- Results ------------------------------------------------------------------------------------------------


class Org(TypedDict):
    id: str
    name: str
    slug: str


class ApiKeyInfo(TypedDict):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    test: bool
    allowed_ips: list[str]
    allowed_domains: list[str]


class Me(TypedDict):
    org: Org
    key: ApiKeyInfo


class Domain(TypedDict):
    domain: str
    status: str
    verified_at: str | None
    created_at: str


class Member(TypedDict):
    email: str
    name: str
    role: str
    joined_at: str


class Price(TypedDict):
    amount: str
    amount_minor: int
    currency: str


class PlanPrices(TypedDict):
    month: Price | None
    year: Price | None


class PlanLimits(TypedDict):
    mailboxes: int | None
    throwaway_mailboxes: int
    domains: int | None
    storage_mb: int | None
    aliases: int | None
    api_emails_per_month: int | None
    newsletter_contacts: int | None
    newsletter_sends_per_month: int | None


class Plan(TypedDict):
    id: str
    name: str
    description: str | None
    is_default: bool
    contact_sales: bool
    prices: PlanPrices
    annual_months_free: int | None
    limits: PlanLimits


class NewsletterTier(TypedDict):
    id: str
    name: str
    contacts: int
    sends_per_month: int
    prices: PlanPrices
    annual_months_free: int | None


class NewsletterLargerVolumes(TypedDict):
    contact_sales: bool
    above_contacts: int


class PlanCatalog(TypedDict):
    plans: list[Plan]
    newsletter_tiers: list[NewsletterTier]
    newsletter_larger_volumes: NewsletterLargerVolumes


class _RecipientResultRequired(TypedDict):
    to: str
    error_code: int
    message: str


class RecipientResult(_RecipientResultRequired, total=False):
    message_id: str
    submitted_at: str


class _SendResultRequired(TypedDict):
    to: str
    error_code: int
    message: str


class SendResult(_SendResultRequired, total=False):
    """The answer to a send. A broadcast also has ``message_stream`` and ``recipient_results``."""

    submitted_at: str
    message_id: str
    message_stream: str
    recipient_results: list[RecipientResult]


class _BatchResultRequired(TypedDict):
    ok: bool
    error_code: int
    message: str


class BatchResult(_BatchResultRequired, total=False):
    """One message of a batch. ``ok`` is ``False`` for a refused message, which has only the error."""

    to: str
    submitted_at: str
    message_id: str
    message_stream: str
    recipient_results: list[RecipientResult]


class EmailRecipient(TypedDict):
    email: str
    name: str | None


class EmailSummary(TypedDict):
    tag: str
    message_id: str
    message_stream: str
    to: list[EmailRecipient]
    cc: list[EmailRecipient]
    bcc: list[EmailRecipient]
    recipients: list[str]
    received_at: str
    from_: str
    subject: str
    status: str
    attachments: list[str]
    track_opens: bool
    track_links: str
    metadata: dict[str, str]
    sandboxed: bool


class EmailEvent(TypedDict):
    recipient: str
    type: str
    received_at: str
    details: str | None


class EmailDetails(EmailSummary):
    text_body: str
    html_body: str
    events: list[EmailEvent]


class EmailList(TypedDict):
    total_count: int
    messages: list[EmailSummary]


class Suppression(TypedDict):
    email_address: str
    suppression_reason: str
    origin: str
    created_at: str


class SuppressionResult(TypedDict):
    email_address: str
    status: str
    message: str | None


class Consent(TypedDict):
    source: str
    at: str


class _ContactRequired(TypedDict):
    id: str
    email: str
    user_id: str | None
    name: str | None
    status: str
    tags: list[str]
    fields: dict[str, str]
    consent: Consent
    created_at: str
    status_changed_at: str


class Contact(_ContactRequired, total=False):
    language: str | None
    lists: list[str]


class ContactUpsert(TypedDict):
    created: bool
    contact: Contact


class ContactList(TypedDict):
    contacts: list[Contact]
    total: int | None


class MailingList(TypedDict):
    id: str
    name: str
    double_opt_in: bool
    member_count: int
    created_at: str


class ContactField(TypedDict):
    key: str
    label: str
    type: str


class ContactTag(TypedDict):
    tag: str
    count: int


class Hook(TypedDict):
    id: str
    event: str
    target_url: str
    created_at: str
    secret: str


class AgentMailbox(TypedDict):
    address: str
    name: str
    kind: str
    status: str
    paused: bool
    expires_at: str | None
    created_at: str


class MailboxKey(TypedDict):
    id: str
    key: str
    access: str
    expires_at: str


class CreatedAgentMailbox(AgentMailbox, total=False):
    """A new mailbox. ``mailbox_key`` is there only when the answer had one: a key object, or ``None``."""

    mailbox_key: MailboxKey | None


class AgentMailboxList(TypedDict):
    mailboxes: list[AgentMailbox]
    next_cursor: str | None


class AgentAddress(TypedDict):
    name: str | None
    address: str


class AgentMessageSummary(TypedDict):
    id: str
    thread_id: str | None
    folder: str
    from_: list[AgentAddress]
    to: list[AgentAddress]
    subject: str
    date: str
    received_at: str
    snippet: str
    labels: list[str]


class AgentLink(TypedDict):
    url: str
    text: str


class AgentAttachment(TypedDict):
    id: str
    filename: str
    content_type: str
    size: int


class AgentMessage(AgentMessageSummary):
    cc: list[AgentAddress]
    text: str | None
    html: str | None
    links: list[AgentLink]
    attachments: list[AgentAttachment]


class AgentMessageList(TypedDict):
    messages: list[AgentMessageSummary]
    next_cursor: str | None


class AgentSendResult(TypedDict):
    message_id: str
    thread_key: str
    to: list[str]


class AttachmentDownload(TypedDict):
    """The bytes of an attachment, with the type and file name the mailbox kept (``None`` when it sent none)."""

    content: bytes
    content_type: str | None
    filename: str | None


class AgentMoved(TypedDict):
    id: str
    folder: str


class AgentLabelled(TypedDict):
    id: str
    labels: list[str]


class _AgentThreadBase(TypedDict):
    id: str
    subject: str
    participants: list[AgentAddress]
    message_count: int
    last_message_at: str
    labels: list[str]


class AgentThreadSummary(_AgentThreadBase):
    snippet: str


class AgentThread(_AgentThreadBase):
    messages: list[AgentMessageSummary]


class AgentThreadList(TypedDict):
    threads: list[AgentThreadSummary]
    next_cursor: str | None


class RuleList(TypedDict):
    allow: list[str]
    block: list[str]


class AgentRules(TypedDict):
    inbound: RuleList
    outbound: RuleList


class AgentPolicy(TypedDict):
    can_send: bool
    paused: bool
    send_daily_cap: int
    sent_today: int
    thread_reply_cap: int
    reply_to_automated: bool
    rules: AgentRules


class AgentWebhookEndpoint(TypedDict):
    id: str
    url: str
    description: str | None
    events: list[str]
    mailboxes: str
    enabled: bool
    disabled_reason: str | None
    secret_hint: str
    created_at: str


class CreatedAgentWebhookEndpoint(AgentWebhookEndpoint):
    """A new endpoint. The ``secret`` that signs its deliveries is in this answer only."""

    secret: str


class WebhookDelivery(TypedDict):
    id: str
    event: str
    status: str
    attempts: int
    last_status: int | None
    last_error: str | None
    last_attempt_at: str | None
    next_attempt_at: str | None
    delivered_at: str | None
    created_at: str


class WebhookDeliveryList(TypedDict):
    deliveries: list[WebhookDelivery]
    total: int
