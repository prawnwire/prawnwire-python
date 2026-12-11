"""The synchronous client."""

from __future__ import annotations

import builtins
import time
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import TypeVar

import httpx

from . import _calls as calls
from . import _http
from . import types as t

T = TypeVar("T")


class _Deadline(Exception):
    """The whole-exchange timeout ran out between two reads of the body."""


class _Transport:
    def __init__(self, config: _http.Config, http_client: httpx.Client | None) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._http = http_client if http_client is not None else httpx.Client()

    def __repr__(self) -> str:
        return f"<Transport base_url={self._config.base_url!r}>"

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def _exchange(self, prepared: _http.Prepared) -> tuple[int, httpx.Headers, bytes]:
        """One round trip. httpx times each network wait; the deadline also bounds a slowly sent body."""
        timeout = self._config.timeout
        deadline = None if timeout is None else time.monotonic() + timeout
        try:
            with self._http.stream(
                prepared.method,
                prepared.url,
                headers=prepared.headers,
                content=prepared.content,
                timeout=timeout,
            ) as response:
                chunks: list[bytes] = []
                for chunk in response.iter_bytes():
                    chunks.append(chunk)
                    if deadline is not None and time.monotonic() > deadline:
                        raise _Deadline
                return response.status_code, response.headers, b"".join(chunks)
        except (httpx.TimeoutException, _Deadline) as exc:
            raise _http.timeout_error(timeout or 0.0) from exc
        except httpx.HTTPError as exc:
            raise _http.network_error(exc) from exc

    def execute(self, call: calls.Call[T]) -> T:
        status, headers, content = self._exchange(_http.prepare(self._config, call))
        return _http.finish(call, status, headers, content)

    def download(self, address: str, id: str, attachment_id: str) -> t.AttachmentDownload:
        call: calls.Call[None] = calls.Call("GET", calls.attachment_path(address, id, attachment_id), lambda _: None)
        status, headers, content = self._exchange(_http.prepare(self._config, call, accept="*/*"))
        return _http.finish_download(status, headers, content)


class Emails:
    """Sending, and reading message activity."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def send(
        self,
        *,
        from_: str,
        to: t.Recipients,
        cc: t.Recipients | None = None,
        bcc: t.Recipients | None = None,
        reply_to: t.Recipients | None = None,
        subject: str | None = None,
        html: str | None = None,
        text: str | None = None,
        headers: t.HeadersInput | None = None,
        tag: str | None = None,
        metadata: Mapping[str, str] | None = None,
        attachments: Sequence[t.Attachment] | None = None,
        track_opens: bool | None = None,
        message_stream: t.MessageStream | None = None,
    ) -> t.SendResult:
        """Send one message. Returns when the API has accepted it for delivery.

        ``to``, ``cc``, ``bcc`` and ``reply_to`` take one address string or a list. Raises
        :class:`PrawnwireError` when the API refuses the message (HTTP 422, ``code`` is the Postmark
        ``ErrorCode``), the key is invalid or lacks the ``email:send`` scope, or the request fails.
        """
        return self._t.execute(
            calls.send_email(
                from_=from_,
                to=to,
                cc=cc,
                bcc=bcc,
                reply_to=reply_to,
                subject=subject,
                html=html,
                text=text,
                headers=headers,
                tag=tag,
                metadata=metadata,
                attachments=attachments,
                track_opens=track_opens,
                message_stream=message_stream,
            )
        )

    def send_batch(self, messages: Sequence[t.EmailMessage]) -> list[t.BatchResult]:
        """Send up to 500 messages in one request: one result per message, in order.

        A message the API refuses comes back as ``{"ok": False, "error_code": ..., "message": ...}``
        instead of raising. It raises only when the whole request fails.
        """
        return self._t.execute(calls.send_batch(messages))

    def list(
        self,
        *,
        count: int | None = None,
        offset: int | None = None,
        status: str | None = None,
        recipient: str | None = None,
        from_email: str | None = None,
        tag: str | None = None,
        subject: str | None = None,
        from_date: t.DateTimeInput | None = None,
        to_date: t.DateTimeInput | None = None,
        message_stream: t.MessageStream | None = None,
    ) -> t.EmailList:
        """List sent and queued messages, newest first. Needs the ``email:read`` scope."""
        return self._t.execute(
            calls.list_emails(
                count=count,
                offset=offset,
                status=status,
                recipient=recipient,
                from_email=from_email,
                tag=tag,
                subject=subject,
                from_date=from_date,
                to_date=to_date,
                message_stream=message_stream,
            )
        )

    def get(self, id: str) -> t.EmailDetails:
        """One message with its bodies and delivery events. A missing message is ``code`` ``701``."""
        return self._t.execute(calls.get_email(id))


class Suppressions:
    """Addresses the organization will not send to (the ``outbound`` stream)."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(
        self,
        *,
        reason: str | None = None,
        origin: str | None = None,
        from_date: t.DateTimeInput | None = None,
        to_date: t.DateTimeInput | None = None,
        email_address: str | None = None,
    ) -> list[t.Suppression]:
        """Suppressed addresses. Needs the ``email:read`` scope."""
        return self._t.execute(
            calls.list_suppressions(
                reason=reason,
                origin=origin,
                from_date=from_date,
                to_date=to_date,
                email_address=email_address,
            )
        )

    def create(self, addresses: str | Sequence[str]) -> builtins.list[t.SuppressionResult]:
        """Suppress addresses. One result per address."""
        return self._t.execute(calls.create_suppressions(addresses))

    def delete(self, addresses: str | Sequence[str]) -> builtins.list[t.SuppressionResult]:
        """Reactivate addresses so mail to them is sent again. One result per address."""
        return self._t.execute(calls.delete_suppressions(addresses))


class Domains:
    """The organization's mail domains."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[t.Domain]:
        """Needs the ``domains:read`` scope."""
        return self._t.execute(calls.list_domains())


class Members:
    """The organization's members."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[t.Member]:
        """Needs the ``members:read`` scope."""
        return self._t.execute(calls.list_members())


class Plans:
    """Public plans and prices."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> t.PlanCatalog:
        return self._t.execute(calls.list_plans())


class Contacts:
    """Newsletter contacts."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def upsert(
        self,
        *,
        email: str,
        name: str | t.Unset | None = t.UNSET,
        fields: Mapping[str, str | int | float | None] | None = None,
        tags: Sequence[str] | None = None,
        lists: Sequence[str] | None = None,
        consent_statement: str | None = None,
    ) -> t.ContactUpsert:
        """Create a contact, or update the one with this email. A new contact needs ``consent_statement``.

        ``name`` left out is not sent; ``name=None`` sends ``null`` and clears the name.
        """
        return self._t.execute(
            calls.upsert_contact(
                email=email,
                name=name,
                fields=fields,
                tags=tags,
                lists=lists,
                consent_statement=consent_statement,
            )
        )

    def list(
        self,
        *,
        email: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        status: str | None = None,
        tag: str | None = None,
    ) -> t.ContactList:
        """A page of contacts. ``total`` is ``None`` for a lookup by ``email``."""
        return self._t.execute(calls.list_contacts(email=email, limit=limit, offset=offset, status=status, tag=tag))

    def recent(self, *, event: t.RecentContactEvent, limit: int | None = None) -> builtins.list[t.Contact]:
        """Contacts that recently subscribed or unsubscribed."""
        return self._t.execute(calls.recent_contacts(event=event, limit=limit))

    def get(self, contact_id: str) -> t.Contact:
        return self._t.execute(calls.get_contact(contact_id))

    def add_tag(self, *, email: str, tag: str) -> t.Contact:
        return self._t.execute(calls.add_contact_tag(email=email, tag=tag))

    def remove_tag(self, *, email: str, tag: str) -> t.Contact:
        return self._t.execute(calls.remove_contact_tag(email=email, tag=tag))


class Lists:
    """Mailing lists."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[t.MailingList]:
        return self._t.execute(calls.list_lists())


class Fields:
    """The custom contact fields the organization defined."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[t.ContactField]:
        return self._t.execute(calls.list_fields())


class Tags:
    """Contact tags with their counts."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[t.ContactTag]:
        return self._t.execute(calls.list_tags())


class Hooks:
    """Webhooks for newsletter contact events."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def create(self, *, event: t.ContactHookEvent, target_url: str) -> t.Hook:
        """Add a hook. The ``secret`` that signs its deliveries is in this answer only."""
        return self._t.execute(calls.create_hook(event=event, target_url=target_url))

    def delete(self, hook_id: str) -> None:
        self._t.execute(calls.delete_hook(hook_id))


class AgentMessages:
    """Messages in an agent mailbox: read them, and send from it."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(
        self,
        address: str,
        *,
        since: t.DateTimeInput | None = None,
        to: str | None = None,
        from_: str | None = None,
        subject: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> t.AgentMessageList:
        """What arrived in the Inbox and Junk folders, newest arrival first."""
        return self._t.execute(
            calls.list_agent_messages(
                address, since=since, to=to, from_=from_, subject=subject, limit=limit, cursor=cursor
            )
        )

    def get(self, address: str, id: str) -> t.AgentMessage:
        """One message with its text, HTML, links and attachments."""
        return self._t.execute(calls.get_agent_message(address, id))

    def send(
        self,
        address: str,
        *,
        to: t.AgentRecipients | None = None,
        cc: t.AgentRecipients | None = None,
        bcc: t.AgentRecipients | None = None,
        subject: str | None = None,
        text: str | None = None,
        html: str | None = None,
        reply_to_message_id: str | None = None,
    ) -> t.AgentSendResult:
        """Send from a kept mailbox, or answer a message with ``reply_to_message_id``.

        Returns when the mailbox accepted the message for delivery, which is not the same as delivered.
        A cap or a rule that refuses it raises :class:`PrawnwireError` with ``code`` ``daily_cap``,
        ``thread_cap``, ``allowance``, ``paused``, ``receive_only``, ``recipient_blocked``,
        ``recipient_not_allowed`` or ``loop_guard``.
        """
        return self._t.execute(
            calls.send_agent_message(
                address,
                to=to,
                cc=cc,
                bcc=bcc,
                subject=subject,
                text=text,
                html=html,
                reply_to_message_id=reply_to_message_id,
            )
        )

    def download_attachment(self, address: str, id: str, attachment_id: str) -> t.AttachmentDownload:
        """An attachment's bytes, with the type and file name the mailbox kept."""
        return self._t.download(address, id, attachment_id)

    def move(self, address: str, id: str, folder: t.MoveFolder) -> t.AgentMoved:
        """Move a message to another folder. The answer carries its new id."""
        return self._t.execute(calls.move_agent_message(address, id, folder))

    def set_labels(
        self, address: str, id: str, *, add: Sequence[str] | None = None, remove: Sequence[str] | None = None
    ) -> t.AgentLabelled:
        """Add and remove labels in one call. Returns all of the message's labels."""
        return self._t.execute(calls.label_agent_message(address, id, add=add, remove=remove))


class AgentThreads:
    """Conversations in an agent mailbox, sent mail included."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self, address: str, *, limit: int | None = None, cursor: str | None = None) -> t.AgentThreadList:
        """Threads, newest activity first."""
        return self._t.execute(calls.list_agent_threads(address, limit=limit, cursor=cursor))

    def get(self, address: str, thread_id: str) -> t.AgentThread:
        """One thread with its messages, oldest first."""
        return self._t.execute(calls.get_agent_thread(address, thread_id))


class AgentMailboxes:
    """Mailboxes your software creates for AI agents and test runners."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport
        self.messages = AgentMessages(transport)
        self.threads = AgentThreads(transport)

    def create(
        self,
        *,
        local_part: str,
        domain: str,
        name: str,
        kind: t.MailboxKind,
        expires_in: int | None = None,
        mailbox_key: t.MailboxKeyRequest | None = None,
    ) -> t.CreatedAgentMailbox:
        """Create a kept or throwaway mailbox.

        ``status`` is ``"ready"``, or ``"creating"`` when the mail server takes long: use :meth:`get` until
        it is ready. With ``mailbox_key`` the result has a ``mailbox_key`` entry: the key, or ``None`` when
        the key could not be made.
        """
        return self._t.execute(
            calls.create_agent_mailbox(
                local_part=local_part,
                domain=domain,
                name=name,
                kind=kind,
                expires_in=expires_in,
                mailbox_key=mailbox_key,
            )
        )

    def list(self, *, limit: int | None = None, cursor: str | None = None) -> t.AgentMailboxList:
        """The mailboxes the key may use, newest first."""
        return self._t.execute(calls.list_agent_mailboxes(limit=limit, cursor=cursor))

    def get(self, address: str) -> t.AgentMailbox:
        return self._t.execute(calls.get_agent_mailbox(address))

    def update(self, address: str, *, name: str | None = None, expires_in: int | None = None) -> t.AgentMailbox:
        """Rename a mailbox, or give a throwaway mailbox a new expiry counted from now."""
        return self._t.execute(calls.update_agent_mailbox(address, name=name, expires_in=expires_in))

    def delete(self, address: str) -> t.AgentMailbox:
        """Queue the deletion of a mailbox and its mail. Returns the mailbox with ``status`` ``"deleting"``."""
        return self._t.execute(calls.delete_agent_mailbox(address))

    def create_key(
        self,
        address: str,
        *,
        access: t.MailboxKeyAccess | None = None,
        days: int | None = None,
        name: str | None = None,
    ) -> t.MailboxKey:
        """Make a ``pwmk_`` key that opens only this mailbox. The key is shown once."""
        return self._t.execute(calls.create_mailbox_key(address, access=access, days=days, name=name))

    def get_policy(self, address: str) -> t.AgentPolicy:
        """The mailbox's caps, pause switch and allow and block lists."""
        return self._t.execute(calls.get_agent_policy(address))

    def update_policy(
        self,
        address: str,
        *,
        send_daily_cap: int | None = None,
        thread_reply_cap: int | None = None,
        reply_to_automated: bool | None = None,
        paused: bool | None = None,
    ) -> t.AgentPolicy:
        """Change the caps, the loop guard setting or the pause switch. What you leave out stays."""
        return self._t.execute(
            calls.update_agent_policy(
                address,
                send_daily_cap=send_daily_cap,
                thread_reply_cap=thread_reply_cap,
                reply_to_automated=reply_to_automated,
                paused=paused,
            )
        )

    def replace_rules(
        self,
        address: str,
        *,
        inbound: t.RuleListInput | None = None,
        outbound: t.RuleListInput | None = None,
    ) -> t.AgentPolicy:
        """Replace the allow and block lists you pass. A list you leave out is kept; an empty one clears it."""
        return self._t.execute(calls.replace_agent_rules(address, inbound=inbound, outbound=outbound))


class AgentWebhooks:
    """Webhook endpoints that hear about agent mailbox events."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def create(
        self, *, url: str, events: Sequence[t.AgentWebhookEvent], description: str | None = None
    ) -> t.CreatedAgentWebhookEndpoint:
        """Add an endpoint. The ``secret`` that signs its deliveries is in this answer only."""
        return self._t.execute(calls.create_agent_webhook(url=url, events=events, description=description))

    def list(self) -> list[t.AgentWebhookEndpoint]:
        return self._t.execute(calls.list_agent_webhooks())

    def get(self, id: str) -> t.AgentWebhookEndpoint:
        return self._t.execute(calls.get_agent_webhook(id))

    def delete(self, id: str) -> None:
        """Delete an endpoint with its delivery log."""
        self._t.execute(calls.delete_agent_webhook(id))

    def deliveries(self, id: str, *, limit: int | None = None, offset: int | None = None) -> t.WebhookDeliveryList:
        """An endpoint's deliveries, newest first."""
        return self._t.execute(calls.list_webhook_deliveries(id, limit=limit, offset=offset))

    def test(self, id: str) -> t.WebhookDelivery:
        """Queue a ``webhook.test`` delivery."""
        return self._t.execute(calls.test_agent_webhook(id))

    def resend(self, id: str, delivery_id: str) -> t.WebhookDelivery:
        """Queue a delivery of the same event again."""
        return self._t.execute(calls.resend_webhook_delivery(id, delivery_id))


class Prawnwire:
    """Client for the Prawnwire API.

    >>> prawnwire = Prawnwire()  # reads PRAWNWIRE_API_KEY
    >>> prawnwire = Prawnwire("pw_live_...", timeout=10)

    Args:
        api_key: A ``pw_live_...`` or ``pw_test_...`` key. Defaults to the ``PRAWNWIRE_API_KEY``
            environment variable. Raises :class:`PrawnwireError` with code ``missing_api_key`` when neither is set.
        base_url: Defaults to ``https://api.prawnwire.com/v1``.
        timeout: Seconds for the whole exchange. Defaults to 30; ``0`` turns the timeout off.
        http_client: Your own ``httpx.Client``, for proxies, retries at the transport level or tests.
            The client never closes one you pass in.

    The client is safe to share between threads. Use it as a context manager, or call :meth:`close`.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = _http.DEFAULT_BASE_URL,
        timeout: float = _http.DEFAULT_TIMEOUT,
        http_client: httpx.Client | None = None,
    ) -> None:
        config = _http.resolve_config(api_key, base_url, timeout)
        self._t = _Transport(config, http_client)
        self.emails = Emails(self._t)
        self.suppressions = Suppressions(self._t)
        self.domains = Domains(self._t)
        self.members = Members(self._t)
        self.plans = Plans(self._t)
        self.contacts = Contacts(self._t)
        self.lists = Lists(self._t)
        self.fields = Fields(self._t)
        self.tags = Tags(self._t)
        self.hooks = Hooks(self._t)
        self.agent_mailboxes = AgentMailboxes(self._t)
        self.agent_webhooks = AgentWebhooks(self._t)

    def __repr__(self) -> str:
        return f"Prawnwire({self._t!r})"

    def me(self) -> t.Me:
        """The organization and key this client is authenticated as, with the key's scopes."""
        return self._t.execute(calls.me())

    def close(self) -> None:
        """Release the connections of the HTTP client this client made."""
        self._t.close()

    def __enter__(self) -> Prawnwire:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
