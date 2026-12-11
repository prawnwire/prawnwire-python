"""The asynchronous client."""

from __future__ import annotations

import asyncio
import builtins
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import TypeVar

import httpx

from . import _calls as calls
from . import _http
from . import types as t

T = TypeVar("T")


class _Transport:
    def __init__(self, config: _http.Config, http_client: httpx.AsyncClient | None) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._http = http_client if http_client is not None else httpx.AsyncClient()

    def __repr__(self) -> str:
        return f"<Transport base_url={self._config.base_url!r}>"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def _read(self, prepared: _http.Prepared) -> tuple[int, httpx.Headers, bytes]:
        async with self._http.stream(
            prepared.method,
            prepared.url,
            headers=prepared.headers,
            content=prepared.content,
            timeout=self._config.timeout,
        ) as response:
            content = await response.aread()
            return response.status_code, response.headers, content

    async def _exchange(self, prepared: _http.Prepared) -> tuple[int, httpx.Headers, bytes]:
        """One round trip, with the timeout covering all of it, body included."""
        timeout = self._config.timeout
        try:
            return await asyncio.wait_for(self._read(prepared), timeout)
        except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
            raise _http.timeout_error(timeout or 0.0) from exc
        except httpx.HTTPError as exc:
            raise _http.network_error(exc) from exc

    async def execute(self, call: calls.Call[T]) -> T:
        status, headers, content = await self._exchange(_http.prepare(self._config, call))
        return _http.finish(call, status, headers, content)

    async def download(self, address: str, id: str, attachment_id: str) -> t.AttachmentDownload:
        call: calls.Call[None] = calls.Call("GET", calls.attachment_path(address, id, attachment_id), lambda _: None)
        status, headers, content = await self._exchange(_http.prepare(self._config, call, accept="*/*"))
        return _http.finish_download(status, headers, content)


class Emails:
    """Sending, and reading message activity."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def send(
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
        return await self._t.execute(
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

    async def send_batch(self, messages: Sequence[t.EmailMessage]) -> list[t.BatchResult]:
        """Send up to 500 messages in one request: one result per message, in order.

        A message the API refuses comes back as ``{"ok": False, "error_code": ..., "message": ...}``
        instead of raising. It raises only when the whole request fails.
        """
        return await self._t.execute(calls.send_batch(messages))

    async def list(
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
        return await self._t.execute(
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

    async def get(self, id: str) -> t.EmailDetails:
        """One message with its bodies and delivery events. A missing message is ``code`` ``701``."""
        return await self._t.execute(calls.get_email(id))


class Suppressions:
    """Addresses the organization will not send to (the ``outbound`` stream)."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(
        self,
        *,
        reason: str | None = None,
        origin: str | None = None,
        from_date: t.DateTimeInput | None = None,
        to_date: t.DateTimeInput | None = None,
        email_address: str | None = None,
    ) -> list[t.Suppression]:
        """Suppressed addresses. Needs the ``email:read`` scope."""
        return await self._t.execute(
            calls.list_suppressions(
                reason=reason,
                origin=origin,
                from_date=from_date,
                to_date=to_date,
                email_address=email_address,
            )
        )

    async def create(self, addresses: str | Sequence[str]) -> builtins.list[t.SuppressionResult]:
        """Suppress addresses. One result per address."""
        return await self._t.execute(calls.create_suppressions(addresses))

    async def delete(self, addresses: str | Sequence[str]) -> builtins.list[t.SuppressionResult]:
        """Reactivate addresses so mail to them is sent again. One result per address."""
        return await self._t.execute(calls.delete_suppressions(addresses))


class Domains:
    """The organization's mail domains."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(self) -> list[t.Domain]:
        """Needs the ``domains:read`` scope."""
        return await self._t.execute(calls.list_domains())


class Members:
    """The organization's members."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(self) -> list[t.Member]:
        """Needs the ``members:read`` scope."""
        return await self._t.execute(calls.list_members())


class Plans:
    """Public plans and prices."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(self) -> t.PlanCatalog:
        return await self._t.execute(calls.list_plans())


class Contacts:
    """Newsletter contacts."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def upsert(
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
        return await self._t.execute(
            calls.upsert_contact(
                email=email,
                name=name,
                fields=fields,
                tags=tags,
                lists=lists,
                consent_statement=consent_statement,
            )
        )

    async def list(
        self,
        *,
        email: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        status: str | None = None,
        tag: str | None = None,
    ) -> t.ContactList:
        """A page of contacts. ``total`` is ``None`` for a lookup by ``email``."""
        return await self._t.execute(
            calls.list_contacts(email=email, limit=limit, offset=offset, status=status, tag=tag)
        )

    async def recent(self, *, event: t.RecentContactEvent, limit: int | None = None) -> builtins.list[t.Contact]:
        """Contacts that recently subscribed or unsubscribed."""
        return await self._t.execute(calls.recent_contacts(event=event, limit=limit))

    async def get(self, contact_id: str) -> t.Contact:
        return await self._t.execute(calls.get_contact(contact_id))

    async def add_tag(self, *, email: str, tag: str) -> t.Contact:
        return await self._t.execute(calls.add_contact_tag(email=email, tag=tag))

    async def remove_tag(self, *, email: str, tag: str) -> t.Contact:
        return await self._t.execute(calls.remove_contact_tag(email=email, tag=tag))


class Lists:
    """Mailing lists."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(self) -> list[t.MailingList]:
        return await self._t.execute(calls.list_lists())


class Fields:
    """The custom contact fields the organization defined."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(self) -> list[t.ContactField]:
        return await self._t.execute(calls.list_fields())


class Tags:
    """Contact tags with their counts."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(self) -> list[t.ContactTag]:
        return await self._t.execute(calls.list_tags())


class Hooks:
    """Webhooks for newsletter contact events."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def create(self, *, event: t.ContactHookEvent, target_url: str) -> t.Hook:
        """Add a hook. The ``secret`` that signs its deliveries is in this answer only."""
        return await self._t.execute(calls.create_hook(event=event, target_url=target_url))

    async def delete(self, hook_id: str) -> None:
        await self._t.execute(calls.delete_hook(hook_id))


class AgentMessages:
    """Messages in an agent mailbox: read them, and send from it."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(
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
        return await self._t.execute(
            calls.list_agent_messages(
                address, since=since, to=to, from_=from_, subject=subject, limit=limit, cursor=cursor
            )
        )

    async def get(self, address: str, id: str) -> t.AgentMessage:
        """One message with its text, HTML, links and attachments."""
        return await self._t.execute(calls.get_agent_message(address, id))

    async def send(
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
        return await self._t.execute(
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

    async def download_attachment(self, address: str, id: str, attachment_id: str) -> t.AttachmentDownload:
        """An attachment's bytes, with the type and file name the mailbox kept."""
        return await self._t.download(address, id, attachment_id)

    async def move(self, address: str, id: str, folder: t.MoveFolder) -> t.AgentMoved:
        """Move a message to another folder. The answer carries its new id."""
        return await self._t.execute(calls.move_agent_message(address, id, folder))

    async def set_labels(
        self, address: str, id: str, *, add: Sequence[str] | None = None, remove: Sequence[str] | None = None
    ) -> t.AgentLabelled:
        """Add and remove labels in one call. Returns all of the message's labels."""
        return await self._t.execute(calls.label_agent_message(address, id, add=add, remove=remove))


class AgentThreads:
    """Conversations in an agent mailbox, sent mail included."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def list(self, address: str, *, limit: int | None = None, cursor: str | None = None) -> t.AgentThreadList:
        """Threads, newest activity first."""
        return await self._t.execute(calls.list_agent_threads(address, limit=limit, cursor=cursor))

    async def get(self, address: str, thread_id: str) -> t.AgentThread:
        """One thread with its messages, oldest first."""
        return await self._t.execute(calls.get_agent_thread(address, thread_id))


class AgentMailboxes:
    """Mailboxes your software creates for AI agents and test runners."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport
        self.messages = AgentMessages(transport)
        self.threads = AgentThreads(transport)

    async def create(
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
        return await self._t.execute(
            calls.create_agent_mailbox(
                local_part=local_part,
                domain=domain,
                name=name,
                kind=kind,
                expires_in=expires_in,
                mailbox_key=mailbox_key,
            )
        )

    async def list(self, *, limit: int | None = None, cursor: str | None = None) -> t.AgentMailboxList:
        """The mailboxes the key may use, newest first."""
        return await self._t.execute(calls.list_agent_mailboxes(limit=limit, cursor=cursor))

    async def get(self, address: str) -> t.AgentMailbox:
        return await self._t.execute(calls.get_agent_mailbox(address))

    async def update(self, address: str, *, name: str | None = None, expires_in: int | None = None) -> t.AgentMailbox:
        """Rename a mailbox, or give a throwaway mailbox a new expiry counted from now."""
        return await self._t.execute(calls.update_agent_mailbox(address, name=name, expires_in=expires_in))

    async def delete(self, address: str) -> t.AgentMailbox:
        """Queue the deletion of a mailbox and its mail. Returns the mailbox with ``status`` ``"deleting"``."""
        return await self._t.execute(calls.delete_agent_mailbox(address))

    async def create_key(
        self,
        address: str,
        *,
        access: t.MailboxKeyAccess | None = None,
        days: int | None = None,
        name: str | None = None,
    ) -> t.MailboxKey:
        """Make a ``pwmk_`` key that opens only this mailbox. The key is shown once."""
        return await self._t.execute(calls.create_mailbox_key(address, access=access, days=days, name=name))

    async def get_policy(self, address: str) -> t.AgentPolicy:
        """The mailbox's caps, pause switch and allow and block lists."""
        return await self._t.execute(calls.get_agent_policy(address))

    async def update_policy(
        self,
        address: str,
        *,
        send_daily_cap: int | None = None,
        thread_reply_cap: int | None = None,
        reply_to_automated: bool | None = None,
        paused: bool | None = None,
    ) -> t.AgentPolicy:
        """Change the caps, the loop guard setting or the pause switch. What you leave out stays."""
        return await self._t.execute(
            calls.update_agent_policy(
                address,
                send_daily_cap=send_daily_cap,
                thread_reply_cap=thread_reply_cap,
                reply_to_automated=reply_to_automated,
                paused=paused,
            )
        )

    async def replace_rules(
        self,
        address: str,
        *,
        inbound: t.RuleListInput | None = None,
        outbound: t.RuleListInput | None = None,
    ) -> t.AgentPolicy:
        """Replace the allow and block lists you pass. A list you leave out is kept; an empty one clears it."""
        return await self._t.execute(calls.replace_agent_rules(address, inbound=inbound, outbound=outbound))


class AgentWebhooks:
    """Webhook endpoints that hear about agent mailbox events."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    async def create(
        self, *, url: str, events: Sequence[t.AgentWebhookEvent], description: str | None = None
    ) -> t.CreatedAgentWebhookEndpoint:
        """Add an endpoint. The ``secret`` that signs its deliveries is in this answer only."""
        return await self._t.execute(calls.create_agent_webhook(url=url, events=events, description=description))

    async def list(self) -> list[t.AgentWebhookEndpoint]:
        return await self._t.execute(calls.list_agent_webhooks())

    async def get(self, id: str) -> t.AgentWebhookEndpoint:
        return await self._t.execute(calls.get_agent_webhook(id))

    async def delete(self, id: str) -> None:
        """Delete an endpoint with its delivery log."""
        await self._t.execute(calls.delete_agent_webhook(id))

    async def deliveries(
        self, id: str, *, limit: int | None = None, offset: int | None = None
    ) -> t.WebhookDeliveryList:
        """An endpoint's deliveries, newest first."""
        return await self._t.execute(calls.list_webhook_deliveries(id, limit=limit, offset=offset))

    async def test(self, id: str) -> t.WebhookDelivery:
        """Queue a ``webhook.test`` delivery."""
        return await self._t.execute(calls.test_agent_webhook(id))

    async def resend(self, id: str, delivery_id: str) -> t.WebhookDelivery:
        """Queue a delivery of the same event again."""
        return await self._t.execute(calls.resend_webhook_delivery(id, delivery_id))


class AsyncPrawnwire:
    """Asynchronous client for the Prawnwire API. Every method is a coroutine; the shape is that of
    :class:`prawnwire.Prawnwire`.

    >>> async with AsyncPrawnwire() as prawnwire:  # reads PRAWNWIRE_API_KEY
    ...     sent = await prawnwire.emails.send(from_="ada@example.com", to="grace@example.org", text="Hi")

    Args:
        api_key: A ``pw_live_...`` or ``pw_test_...`` key. Defaults to the ``PRAWNWIRE_API_KEY``
            environment variable. Raises :class:`PrawnwireError` with code ``missing_api_key`` when neither is set.
        base_url: Defaults to ``https://api.prawnwire.com/v1``.
        timeout: Seconds for the whole exchange. Defaults to 30; ``0`` turns the timeout off.
        http_client: Your own ``httpx.AsyncClient``. The client never closes one you pass in.

    Use it as an async context manager, or await :meth:`aclose`. Share one client within one event loop.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = _http.DEFAULT_BASE_URL,
        timeout: float = _http.DEFAULT_TIMEOUT,
        http_client: httpx.AsyncClient | None = None,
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
        return f"AsyncPrawnwire({self._t!r})"

    async def me(self) -> t.Me:
        """The organization and key this client is authenticated as, with the key's scopes."""
        return await self._t.execute(calls.me())

    async def aclose(self) -> None:
        """Release the connections of the HTTP client this client made."""
        await self._t.aclose()

    async def __aenter__(self) -> AsyncPrawnwire:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()
