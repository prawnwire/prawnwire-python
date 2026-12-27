"""The synchronous client."""

from __future__ import annotations

import builtins
import time
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any, TypeVar, cast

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

    def send_with_template(
        self,
        *,
        from_: str,
        to: t.Recipients,
        template_model: Mapping[str, Any],
        template_id: int | None = None,
        template_alias: str | None = None,
        cc: t.Recipients | None = None,
        bcc: t.Recipients | None = None,
        reply_to: t.Recipients | None = None,
        headers: t.HeadersInput | None = None,
        tag: str | None = None,
        metadata: Mapping[str, str] | None = None,
        attachments: Sequence[t.Attachment] | None = None,
        message_stream: str | None = None,
        inline_css: bool | None = None,
        add_to_contacts: bool | None = None,
    ) -> t.SendResult:
        """Send one message with a template.

        Give ``template_id`` or ``template_alias``, and the values the template writes in ``template_model``.
        Takes the fields of :meth:`send` except ``subject``, ``html`` and ``text``. The keys of ``template_model``
        are yours and are never renamed. A value the template writes outside any section is required: a model
        without it is refused with code ``1120``. Needs the ``email:send`` scope.
        """
        message = calls._set(
            {
                "from_": from_,
                "to": to,
                "template_model": template_model,
                "template_id": template_id,
                "template_alias": template_alias,
                "cc": cc,
                "bcc": bcc,
                "reply_to": reply_to,
                "headers": headers,
                "tag": tag,
                "metadata": metadata,
                "attachments": attachments,
                "message_stream": message_stream,
                "inline_css": inline_css,
                "add_to_contacts": add_to_contacts,
            }
        )
        return self._t.execute(calls.send_with_template(cast("t.TemplateMessage", message)))

    def send_batch_with_templates(self, messages: Sequence[t.TemplateMessage]) -> list[t.BatchResult]:
        """Send up to 500 template messages in one request.

        One result per message, in order, like :meth:`send_batch`.
        """
        return self._t.execute(calls.send_batch_with_templates(messages))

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

    def settings(self, stream: str) -> dict[str, Any]:
        """How long hard bounces stay suppressed."""
        return self._t.execute(calls.generic("GET", f"/message-streams/{calls.segment(stream)}/suppressions/settings"))

    def update_settings(self, stream: str, *, hard_bounce_expiry_days: int) -> dict[str, Any]:
        """Lift hard bounces after a number of days, or keep them."""
        return self._t.execute(
            calls.generic(
                "PUT",
                f"/message-streams/{calls.segment(stream)}/suppressions/settings",
                body=calls.only({"HardBounceExpiryDays": hard_bounce_expiry_days}),
            )
        )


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
        email: str | None = None,
        user_id: str | None = None,
        name: str | t.Unset | None = t.UNSET,
        language: str | t.Unset | None = t.UNSET,
        subscribed: bool | None = None,
        fields: Mapping[str, str | int | float | None] | None = None,
        tags: Sequence[str] | None = None,
        lists: Sequence[str] | None = None,
        consent_statement: str | None = None,
    ) -> t.ContactUpsert:
        """Create a contact, or update the one with this email or ``user_id``.

        A new contact needs ``email`` and ``consent_statement``. ``name`` and ``language`` left out are not sent;
        ``None`` sends ``null`` and clears them. ``subscribed=False`` keeps a new contact out of the audience, or
        unsubscribes an existing one.
        """
        return self._t.execute(
            calls.upsert_contact(
                email=email,
                user_id=user_id,
                name=name,
                language=language,
                subscribed=subscribed,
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
        user_id: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        status: str | None = None,
        tag: str | None = None,
    ) -> t.ContactList:
        """A page of contacts. ``total`` is ``None`` for a lookup by ``email`` or ``user_id``."""
        return self._t.execute(
            calls.list_contacts(email=email, user_id=user_id, limit=limit, offset=offset, status=status, tag=tag)
        )

    def recent(self, *, event: t.RecentContactEvent, limit: int | None = None) -> builtins.list[t.Contact]:
        """Contacts that recently subscribed or unsubscribed."""
        return self._t.execute(calls.recent_contacts(event=event, limit=limit))

    def get(self, contact_id: str) -> t.Contact:
        return self._t.execute(calls.get_contact(contact_id))

    def add_tag(self, *, tag: str, email: str | None = None, user_id: str | None = None) -> t.Contact:
        """Add a tag to a subscribed contact, found by ``email`` or ``user_id``."""
        return self._t.execute(calls.add_contact_tag(email=email, user_id=user_id, tag=tag))

    def remove_tag(self, *, tag: str, email: str | None = None, user_id: str | None = None) -> t.Contact:
        return self._t.execute(calls.remove_contact_tag(email=email, user_id=user_id, tag=tag))

    def batch(self, contacts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Create or update up to 1,000 contacts."""
        return self._t.execute(calls.generic("POST", "/contacts/batch", body={"contacts": list(contacts)}))

    def delete(self, *, email: str | t.Unset = t.UNSET, user_id: str | t.Unset = t.UNSET) -> dict[str, Any]:
        """Delete a contact."""
        return self._t.execute(
            calls.generic("POST", "/contacts/delete", body=calls.only({"email": email, "user_id": user_id}))
        )

    def suppression(self, *, email: str | None = None, user_id: str | None = None) -> dict[str, Any]:
        """Whether a contact is kept from newsletter mail, and why."""
        return self._t.execute(
            calls.generic("GET", "/contacts/suppression", query=calls.query({"email": email, "user_id": user_id}))
        )

    def suppression_remove(self, *, email: str | t.Unset = t.UNSET, user_id: str | t.Unset = t.UNSET) -> dict[str, Any]:
        """Subscribe a bounced contact again."""
        return self._t.execute(
            calls.generic("POST", "/contacts/suppression/remove", body=calls.only({"email": email, "user_id": user_id}))
        )


class Lists:
    """Mailing lists."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[t.MailingList]:
        return self._t.execute(calls.list_lists())

    def create(
        self,
        *,
        name: str,
        double_opt_in: bool | t.Unset = t.UNSET,
        newsletter_domain_id: str | t.Unset = t.UNSET,
        from_label: str | t.Unset = t.UNSET,
        from_name: str | t.Unset = t.UNSET,
        reply_to: str | t.Unset = t.UNSET,
        auto_bcc: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Create a list."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/lists",
                body=calls.only(
                    {
                        "name": name,
                        "double_opt_in": double_opt_in,
                        "newsletter_domain_id": newsletter_domain_id,
                        "from_label": from_label,
                        "from_name": from_name,
                        "reply_to": reply_to,
                        "auto_bcc": auto_bcc,
                    }
                ),
            )
        )

    def get(self, list_id: str) -> dict[str, Any]:
        """A list with its settings."""
        return self._t.execute(calls.generic("GET", f"/lists/{calls.segment(list_id)}"))

    def update(
        self,
        list_id: str,
        *,
        name: str | t.Unset = t.UNSET,
        double_opt_in: bool | t.Unset = t.UNSET,
        newsletter_domain_id: str | t.Unset = t.UNSET,
        from_label: str | t.Unset = t.UNSET,
        from_name: str | t.Unset = t.UNSET,
        reply_to: str | t.Unset = t.UNSET,
        auto_bcc: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Change a list."""
        return self._t.execute(
            calls.generic(
                "PATCH",
                f"/lists/{calls.segment(list_id)}",
                body=calls.only(
                    {
                        "name": name,
                        "double_opt_in": double_opt_in,
                        "newsletter_domain_id": newsletter_domain_id,
                        "from_label": from_label,
                        "from_name": from_name,
                        "reply_to": reply_to,
                        "auto_bcc": auto_bcc,
                    }
                ),
            )
        )

    def delete(self, list_id: str) -> dict[str, Any]:
        """Delete a list; its contacts stay."""
        return self._t.execute(calls.generic("DELETE", f"/lists/{calls.segment(list_id)}"))

    def set_footer(self, list_id: str, *, footer_id: str) -> dict[str, Any]:
        """Give a list its own footer, or null for the default."""
        return self._t.execute(
            calls.generic("PUT", f"/lists/{calls.segment(list_id)}/footer", body=calls.only({"footer_id": footer_id}))
        )


class Fields:
    """The custom contact fields the organization defined."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[t.ContactField]:
        return self._t.execute(calls.list_fields())

    def create(self, *, key: str, label: str, type: str) -> dict[str, Any]:
        """Create a contact field."""
        return self._t.execute(
            calls.generic("POST", "/fields", body=calls.only({"key": key, "label": label, "type": type}))
        )

    def delete(self, key: str) -> dict[str, Any]:
        """Delete a contact field."""
        return self._t.execute(calls.generic("DELETE", f"/fields/{calls.segment(key)}"))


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


class Templates:
    """Your own templates, for sending with ``emails.send_with_template``. Needs the ``templates`` scope."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(
        self,
        *,
        count: int | None = None,
        offset: int | None = None,
        template_type: str | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """List templates."""
        return self._t.execute(
            calls.generic(
                "GET",
                "/templates",
                query=calls.query({"Count": count, "Offset": offset, "TemplateType": template_type}),
            )
        )

    def create(
        self,
        *,
        name: str | t.Unset = t.UNSET,
        alias: str | t.Unset | None = t.UNSET,
        subject: str | t.Unset = t.UNSET,
        html_body: str | t.Unset = t.UNSET,
        text_body: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Create a template."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/templates",
                body=calls.only(
                    {"Name": name, "Alias": alias, "Subject": subject, "HtmlBody": html_body, "TextBody": text_body}
                ),
            )
        )

    def validate(
        self,
        *,
        subject: str | t.Unset = t.UNSET,
        html_body: str | t.Unset = t.UNSET,
        text_body: str | t.Unset = t.UNSET,
        test_render_model: Mapping[str, Any] | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Validate template content."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/templates/validate",
                body=calls.only(
                    {
                        "Subject": subject,
                        "HtmlBody": html_body,
                        "TextBody": text_body,
                        "TestRenderModel": test_render_model,
                    }
                ),
            )
        )

    def stats(self, template_id_or_alias: str) -> dict[str, Any]:
        """Counts for a template."""
        return self._t.execute(calls.generic("GET", f"/templates/{calls.segment(template_id_or_alias)}/stats"))

    def get(self, template_id_or_alias: str) -> dict[str, Any]:
        """Get a template."""
        return self._t.execute(calls.generic("GET", f"/templates/{calls.segment(template_id_or_alias)}"))

    def edit(
        self,
        template_id_or_alias: str,
        *,
        name: str | t.Unset = t.UNSET,
        alias: str | t.Unset | None = t.UNSET,
        subject: str | t.Unset = t.UNSET,
        html_body: str | t.Unset = t.UNSET,
        text_body: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Edit a template."""
        return self._t.execute(
            calls.generic(
                "PUT",
                f"/templates/{calls.segment(template_id_or_alias)}",
                body=calls.only(
                    {"Name": name, "Alias": alias, "Subject": subject, "HtmlBody": html_body, "TextBody": text_body}
                ),
            )
        )

    def delete(self, template_id_or_alias: str) -> dict[str, Any]:
        """Delete a template."""
        return self._t.execute(calls.generic("DELETE", f"/templates/{calls.segment(template_id_or_alias)}"))


class Events:
    """Events about your contacts. They start flows and show in a contact's history."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def send(
        self,
        *,
        idempotency_key: str | None = None,
        name: str,
        email: str | t.Unset = t.UNSET,
        user_id: str | t.Unset = t.UNSET,
        properties: Mapping[str, Any] | t.Unset = t.UNSET,
        fields: Mapping[str, Any] | t.Unset = t.UNSET,
        lists: Mapping[str, Any] | t.Unset = t.UNSET,
        consent_statement: str | t.Unset = t.UNSET,
        occurred_at: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Send an event about a contact."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/events",
                headers=calls.query({"Idempotency-Key": idempotency_key}),
                body=calls.only(
                    {
                        "name": name,
                        "email": email,
                        "user_id": user_id,
                        "properties": properties,
                        "fields": fields,
                        "lists": lists,
                        "consent_statement": consent_statement,
                        "occurred_at": occurred_at,
                    }
                ),
            )
        )

    def batch(self, events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Record up to 1,000 events."""
        return self._t.execute(calls.generic("POST", "/events/batch", body={"events": list(events)}))

    def names(self) -> builtins.list[dict[str, Any]]:
        """List event names."""
        return self._t.execute(calls.generic("GET", "/events/names"))

    def declare(self, *, name: str, properties: Mapping[str, Any] | t.Unset = t.UNSET) -> dict[str, Any]:
        """Declare an event name and its property types."""
        return self._t.execute(
            calls.generic("POST", "/events/names", body=calls.only({"name": name, "properties": properties}))
        )


class Segments:
    """Saved segments of a list."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self, *, list_id: str | None = None) -> builtins.list[dict[str, Any]]:
        """A list's segments."""
        return self._t.execute(calls.generic("GET", "/segments", query=calls.query({"list_id": list_id})))

    def create(self, *, list_id: str, name: str, criteria: Mapping[str, Any]) -> dict[str, Any]:
        """Save a segment."""
        return self._t.execute(
            calls.generic(
                "POST", "/segments", body=calls.only({"list_id": list_id, "name": name, "criteria": criteria})
            )
        )

    def count(self, *, list_id: str, criteria: Mapping[str, Any]) -> dict[str, Any]:
        """Count who criteria match, before saving."""
        return self._t.execute(
            calls.generic("POST", "/segments/count", body=calls.only({"list_id": list_id, "criteria": criteria}))
        )

    def update(
        self,
        segment_id: str,
        *,
        name: str | t.Unset = t.UNSET,
        criteria: Mapping[str, Any] | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Change a segment."""
        return self._t.execute(
            calls.generic(
                "PATCH", f"/segments/{calls.segment(segment_id)}", body=calls.only({"name": name, "criteria": criteria})
            )
        )

    def delete(self, segment_id: str) -> dict[str, Any]:
        """Delete a segment no campaign, flow or goal uses."""
        return self._t.execute(calls.generic("DELETE", f"/segments/{calls.segment(segment_id)}"))


class Forms:
    """Signup forms."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> builtins.list[dict[str, Any]]:
        """Signup forms, each with its address."""
        return self._t.execute(calls.generic("GET", "/forms"))

    def create(
        self,
        *,
        list_id: str,
        form_slug: str,
        fields: Sequence[Any] | t.Unset = t.UNSET,
        allowed_origins: Sequence[Any] | t.Unset = t.UNSET,
        confirmation_subject: str,
        title: str | t.Unset = t.UNSET,
        extra_list_ids: Sequence[Any] | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Create a signup form."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/forms",
                body=calls.only(
                    {
                        "list_id": list_id,
                        "form_slug": form_slug,
                        "fields": fields,
                        "allowed_origins": allowed_origins,
                        "confirmation_subject": confirmation_subject,
                        "title": title,
                        "extra_list_ids": extra_list_ids,
                    }
                ),
            )
        )

    def update(
        self,
        form_id: str,
        *,
        fields: Sequence[Any] | t.Unset = t.UNSET,
        allowed_origins: Sequence[Any] | t.Unset = t.UNSET,
        confirmation_subject: str | t.Unset = t.UNSET,
        title: str | t.Unset = t.UNSET,
        extra_list_ids: Sequence[Any] | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Change a signup form."""
        return self._t.execute(
            calls.generic(
                "PATCH",
                f"/forms/{calls.segment(form_id)}",
                body=calls.only(
                    {
                        "fields": fields,
                        "allowed_origins": allowed_origins,
                        "confirmation_subject": confirmation_subject,
                        "title": title,
                        "extra_list_ids": extra_list_ids,
                    }
                ),
            )
        )

    def delete(self, form_id: str) -> dict[str, Any]:
        """Delete a signup form."""
        return self._t.execute(calls.generic("DELETE", f"/forms/{calls.segment(form_id)}"))


class Goals:
    """Goals a campaign is measured against."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> builtins.list[dict[str, Any]]:
        """Goals."""
        return self._t.execute(calls.generic("GET", "/goals"))

    def create(
        self,
        *,
        name: str,
        segment_id: str | t.Unset = t.UNSET,
        rule: Mapping[str, Any],
        window_days: int,
    ) -> dict[str, Any]:
        """Create a goal."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/goals",
                body=calls.only({"name": name, "segment_id": segment_id, "rule": rule, "window_days": window_days}),
            )
        )

    def update(
        self,
        goal_id: str,
        *,
        name: str | t.Unset = t.UNSET,
        segment_id: str | t.Unset = t.UNSET,
        rule: Mapping[str, Any] | t.Unset = t.UNSET,
        window_days: int | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Change a goal."""
        return self._t.execute(
            calls.generic(
                "PATCH",
                f"/goals/{calls.segment(goal_id)}",
                body=calls.only({"name": name, "segment_id": segment_id, "rule": rule, "window_days": window_days}),
            )
        )

    def delete(self, goal_id: str) -> dict[str, Any]:
        """Delete a goal."""
        return self._t.execute(calls.generic("DELETE", f"/goals/{calls.segment(goal_id)}"))


class Folders:
    """Folders for campaigns, flows and components."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self, *, kind: str | None = None) -> builtins.list[dict[str, Any]]:
        """Folders of a kind."""
        return self._t.execute(calls.generic("GET", "/folders", query=calls.query({"kind": kind})))

    def create(self, *, kind: str, name: str) -> dict[str, Any]:
        """Create a folder."""
        return self._t.execute(calls.generic("POST", "/folders", body=calls.only({"kind": kind, "name": name})))

    def rename(self, folder_id: str, *, name: str) -> dict[str, Any]:
        """Rename a folder."""
        return self._t.execute(
            calls.generic("PATCH", f"/folders/{calls.segment(folder_id)}", body=calls.only({"name": name}))
        )

    def delete(self, folder_id: str) -> dict[str, Any]:
        """Delete a folder; its items stay."""
        return self._t.execute(calls.generic("DELETE", f"/folders/{calls.segment(folder_id)}"))

    def move(self, *, kind: str, item_id: str, folder_id: str) -> dict[str, Any]:
        """Move an item into a folder, or out."""
        return self._t.execute(
            calls.generic(
                "POST", "/folders/move", body=calls.only({"kind": kind, "item_id": item_id, "folder_id": folder_id})
            )
        )


class Campaigns:
    """Newsletter campaigns."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self, *, limit: int | None = None, offset: int | None = None) -> builtins.list[dict[str, Any]]:
        """List campaigns, newest first."""
        return self._t.execute(
            calls.generic("GET", "/campaigns", query=calls.query({"limit": limit, "offset": offset}))
        )

    def create(
        self,
        *,
        list_id: str,
        segment_id: str | t.Unset = t.UNSET,
        template_id: str | t.Unset = t.UNSET,
        subject: str,
        from_label: str,
        from_name: str,
        reply_to: str | t.Unset = t.UNSET,
        link_tracking: bool | t.Unset = t.UNSET,
        open_tracking: bool | t.Unset = t.UNSET,
        send_timing: str | t.Unset = t.UNSET,
        send_local_minute: int | t.Unset = t.UNSET,
        blocks: Mapping[str, Any] | t.Unset = t.UNSET,
        markup: str | t.Unset = t.UNSET,
        html: str | t.Unset = t.UNSET,
        text: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Create a draft."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/campaigns",
                body=calls.only(
                    {
                        "list_id": list_id,
                        "segment_id": segment_id,
                        "template_id": template_id,
                        "subject": subject,
                        "from_label": from_label,
                        "from_name": from_name,
                        "reply_to": reply_to,
                        "link_tracking": link_tracking,
                        "open_tracking": open_tracking,
                        "send_timing": send_timing,
                        "send_local_minute": send_local_minute,
                        "blocks": blocks,
                        "markup": markup,
                        "html": html,
                        "text": text,
                    }
                ),
            )
        )

    def get(self, campaign_id: str) -> dict[str, Any]:
        """A campaign with its body."""
        return self._t.execute(calls.generic("GET", f"/campaigns/{calls.segment(campaign_id)}"))

    def update(
        self,
        campaign_id: str,
        *,
        revision: int,
        list_id: str | t.Unset = t.UNSET,
        segment_id: str | t.Unset = t.UNSET,
        template_id: str | t.Unset = t.UNSET,
        subject: str | t.Unset = t.UNSET,
        from_label: str | t.Unset = t.UNSET,
        from_name: str | t.Unset = t.UNSET,
        reply_to: str | t.Unset = t.UNSET,
        link_tracking: bool | t.Unset = t.UNSET,
        open_tracking: bool | t.Unset = t.UNSET,
        send_timing: str | t.Unset = t.UNSET,
        send_local_minute: int | t.Unset = t.UNSET,
        blocks: Mapping[str, Any] | t.Unset = t.UNSET,
        markup: str | t.Unset = t.UNSET,
        html: str | t.Unset = t.UNSET,
        text: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Edit a draft, naming the revision it edits."""
        return self._t.execute(
            calls.generic(
                "PATCH",
                f"/campaigns/{calls.segment(campaign_id)}",
                body=calls.only(
                    {
                        "revision": revision,
                        "list_id": list_id,
                        "segment_id": segment_id,
                        "template_id": template_id,
                        "subject": subject,
                        "from_label": from_label,
                        "from_name": from_name,
                        "reply_to": reply_to,
                        "link_tracking": link_tracking,
                        "open_tracking": open_tracking,
                        "send_timing": send_timing,
                        "send_local_minute": send_local_minute,
                        "blocks": blocks,
                        "markup": markup,
                        "html": html,
                        "text": text,
                    }
                ),
            )
        )

    def duplicate(self, campaign_id: str) -> dict[str, Any]:
        """Copy a campaign into a new draft."""
        return self._t.execute(calls.generic("POST", f"/campaigns/{calls.segment(campaign_id)}/duplicate"))

    def submit(self, campaign_id: str, *, send_at: str | t.Unset = t.UNSET) -> dict[str, Any]:
        """Send a draft to its checks."""
        return self._t.execute(
            calls.generic(
                "POST", f"/campaigns/{calls.segment(campaign_id)}/submit", body=calls.maybe({"send_at": send_at})
            )
        )

    def schedule(self, campaign_id: str, *, send_at: str) -> dict[str, Any]:
        """Send a draft to its checks, to start at a set time."""
        return self._t.execute(
            calls.generic(
                "POST", f"/campaigns/{calls.segment(campaign_id)}/schedule", body=calls.only({"send_at": send_at})
            )
        )

    def pause(self, campaign_id: str) -> dict[str, Any]:
        """Pause a scheduled or sending campaign."""
        return self._t.execute(calls.generic("POST", f"/campaigns/{calls.segment(campaign_id)}/pause"))

    def resume(self, campaign_id: str) -> dict[str, Any]:
        """Continue a campaign you paused."""
        return self._t.execute(calls.generic("POST", f"/campaigns/{calls.segment(campaign_id)}/resume"))

    def cancel(self, campaign_id: str) -> dict[str, Any]:
        """Stop a campaign for good."""
        return self._t.execute(calls.generic("POST", f"/campaigns/{calls.segment(campaign_id)}/cancel"))

    def report(self, campaign_id: str) -> dict[str, Any]:
        """Where a campaign stands and how it did."""
        return self._t.execute(calls.generic("GET", f"/campaigns/{calls.segment(campaign_id)}/report"))

    def attach_goal(self, campaign_id: str, *, goal_id: str) -> dict[str, Any]:
        """Attach a goal to a campaign before it sends, or detach it."""
        return self._t.execute(
            calls.generic(
                "POST", f"/campaigns/{calls.segment(campaign_id)}/goal", body=calls.only({"goal_id": goal_id})
            )
        )


class Flows:
    """Automated flows."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self, *, list_id: str | None = None) -> builtins.list[dict[str, Any]]:
        """List flows."""
        return self._t.execute(calls.generic("GET", "/flows", query=calls.query({"list_id": list_id})))

    def create(
        self,
        *,
        list_id: str,
        name: str,
        trigger: Mapping[str, Any],
        reentry: bool | t.Unset = t.UNSET,
        reentry_days: int | t.Unset = t.UNSET,
        segment_id: str | t.Unset = t.UNSET,
        audience: str | t.Unset = t.UNSET,
        steps: Sequence[Any],
    ) -> dict[str, Any]:
        """Create a flow, off."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/flows",
                body=calls.only(
                    {
                        "list_id": list_id,
                        "name": name,
                        "trigger": trigger,
                        "reentry": reentry,
                        "reentry_days": reentry_days,
                        "segment_id": segment_id,
                        "audience": audience,
                        "steps": steps,
                    }
                ),
            )
        )

    def get(self, flow_id: str) -> dict[str, Any]:
        """A flow with its steps and each email's sends."""
        return self._t.execute(calls.generic("GET", f"/flows/{calls.segment(flow_id)}"))

    def update(
        self,
        flow_id: str,
        *,
        revision: int,
        name: str | t.Unset = t.UNSET,
        trigger: Mapping[str, Any] | t.Unset = t.UNSET,
        reentry: bool | t.Unset = t.UNSET,
        reentry_days: int | t.Unset = t.UNSET,
        segment_id: str | t.Unset = t.UNSET,
        audience: str | t.Unset = t.UNSET,
        steps: Sequence[Any] | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Edit a flow, naming the revision it edits."""
        return self._t.execute(
            calls.generic(
                "PATCH",
                f"/flows/{calls.segment(flow_id)}",
                body=calls.only(
                    {
                        "revision": revision,
                        "name": name,
                        "trigger": trigger,
                        "reentry": reentry,
                        "reentry_days": reentry_days,
                        "segment_id": segment_id,
                        "audience": audience,
                        "steps": steps,
                    }
                ),
            )
        )

    def duplicate(self, flow_id: str) -> dict[str, Any]:
        """Copy a flow, off."""
        return self._t.execute(calls.generic("POST", f"/flows/{calls.segment(flow_id)}/duplicate"))

    def turn_on(self, flow_id: str) -> dict[str, Any]:
        """Turn a flow on."""
        return self._t.execute(calls.generic("POST", f"/flows/{calls.segment(flow_id)}/turn-on"))

    def turn_off(self, flow_id: str) -> dict[str, Any]:
        """Turn a flow off."""
        return self._t.execute(calls.generic("POST", f"/flows/{calls.segment(flow_id)}/turn-off"))

    def pause(self, flow_id: str) -> dict[str, Any]:
        """Pause a flow, keeping every run where it is."""
        return self._t.execute(calls.generic("POST", f"/flows/{calls.segment(flow_id)}/pause"))

    def resume(self, flow_id: str) -> dict[str, Any]:
        """Resume a paused flow."""
        return self._t.execute(calls.generic("POST", f"/flows/{calls.segment(flow_id)}/resume"))

    def stop(self, flow_id: str) -> dict[str, Any]:
        """End every run of a flow."""
        return self._t.execute(calls.generic("POST", f"/flows/{calls.segment(flow_id)}/stop"))

    def backfill(self, flow_id: str, *, scope: Mapping[str, Any], dry_run: bool | t.Unset = t.UNSET) -> dict[str, Any]:
        """Add contacts who already match."""
        return self._t.execute(
            calls.generic(
                "POST",
                f"/flows/{calls.segment(flow_id)}/backfill",
                body=calls.only({"scope": scope, "dry_run": dry_run}),
            )
        )

    def report(self, flow_id: str) -> dict[str, Any]:
        """Runs, each step's results and each split test's lanes."""
        return self._t.execute(calls.generic("GET", f"/flows/{calls.segment(flow_id)}/report"))


class Newsletters:
    """Render, check and test an email before it goes out."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def render(
        self,
        *,
        campaign_id: str | t.Unset = t.UNSET,
        template_id: str | t.Unset = t.UNSET,
        blocks: Mapping[str, Any] | t.Unset = t.UNSET,
        markup: str | t.Unset = t.UNSET,
        html: str | t.Unset = t.UNSET,
        subject: str | t.Unset = t.UNSET,
        list_id: str | t.Unset = t.UNSET,
        contact: Mapping[str, Any] | t.Unset = t.UNSET,
        sample: Mapping[str, Any] | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Render an email as one reader gets it."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/newsletters/render",
                body=calls.only(
                    {
                        "campaign_id": campaign_id,
                        "template_id": template_id,
                        "blocks": blocks,
                        "markup": markup,
                        "html": html,
                        "subject": subject,
                        "list_id": list_id,
                        "contact": contact,
                        "sample": sample,
                    }
                ),
            )
        )

    def check(
        self,
        *,
        campaign_id: str | t.Unset = t.UNSET,
        template_id: str | t.Unset = t.UNSET,
        blocks: Mapping[str, Any] | t.Unset = t.UNSET,
        markup: str | t.Unset = t.UNSET,
        html: str | t.Unset = t.UNSET,
        subject: str | t.Unset = t.UNSET,
        list_id: str | t.Unset = t.UNSET,
        kind: str | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Run the pre-send checks."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/newsletters/check",
                body=calls.only(
                    {
                        "campaign_id": campaign_id,
                        "template_id": template_id,
                        "blocks": blocks,
                        "markup": markup,
                        "html": html,
                        "subject": subject,
                        "list_id": list_id,
                        "kind": kind,
                    }
                ),
            )
        )

    def test(self, *, campaign_id: str, recipients: Sequence[Any]) -> dict[str, Any]:
        """Send a test copy of a campaign to the team."""
        return self._t.execute(
            calls.generic(
                "POST", "/newsletters/test", body=calls.only({"campaign_id": campaign_id, "recipients": recipients})
            )
        )


class Themes:
    """Email themes."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> builtins.list[dict[str, Any]]:
        """List themes."""
        return self._t.execute(calls.generic("GET", "/themes"))

    def create(self, *, name: str, style: Mapping[str, Any]) -> dict[str, Any]:
        """Create a theme."""
        return self._t.execute(calls.generic("POST", "/themes", body=calls.only({"name": name, "style": style})))

    def update(
        self,
        theme_id: str,
        *,
        name: str | t.Unset = t.UNSET,
        style: Mapping[str, Any] | t.Unset = t.UNSET,
    ) -> dict[str, Any]:
        """Change a theme and restyle the emails built with it."""
        return self._t.execute(
            calls.generic(
                "PATCH", f"/themes/{calls.segment(theme_id)}", body=calls.only({"name": name, "style": style})
            )
        )

    def delete(self, theme_id: str) -> dict[str, Any]:
        """Delete a theme."""
        return self._t.execute(calls.generic("DELETE", f"/themes/{calls.segment(theme_id)}"))

    def set_default(self, theme_id: str) -> dict[str, Any]:
        """Make a theme the one new emails start with."""
        return self._t.execute(calls.generic("POST", f"/themes/{calls.segment(theme_id)}/default"))


class Components:
    """Reusable blocks for emails."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self, *, folder_id: str | None = None) -> builtins.list[dict[str, Any]]:
        """List components."""
        return self._t.execute(calls.generic("GET", "/components", query=calls.query({"folder_id": folder_id})))

    def create(self, *, name: str, blocks: Sequence[Any]) -> dict[str, Any]:
        """Create a component."""
        return self._t.execute(calls.generic("POST", "/components", body=calls.only({"name": name, "blocks": blocks})))

    def get(self, component_id: str) -> dict[str, Any]:
        """A component and where it is used."""
        return self._t.execute(calls.generic("GET", f"/components/{calls.segment(component_id)}"))

    def update(
        self,
        component_id: str,
        *,
        name: str | t.Unset = t.UNSET,
        blocks: Sequence[Any] | t.Unset = t.UNSET,
        confirm: bool | t.Unset = t.UNSET,
        revision: int,
    ) -> dict[str, Any]:
        """Change a component and its unedited copies."""
        return self._t.execute(
            calls.generic(
                "PATCH",
                f"/components/{calls.segment(component_id)}",
                body=calls.only({"name": name, "blocks": blocks, "confirm": confirm, "revision": revision}),
            )
        )

    def delete(self, component_id: str) -> dict[str, Any]:
        """Delete a component."""
        return self._t.execute(calls.generic("DELETE", f"/components/{calls.segment(component_id)}"))


class Footers:
    """Email footers."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> builtins.list[dict[str, Any]]:
        """List footers."""
        return self._t.execute(calls.generic("GET", "/footers"))

    def create(
        self,
        *,
        name: str,
        placement: str | t.Unset = t.UNSET,
        list_blocks: Sequence[Any],
        all_blocks: Sequence[Any],
    ) -> dict[str, Any]:
        """Create a footer."""
        return self._t.execute(
            calls.generic(
                "POST",
                "/footers",
                body=calls.only(
                    {"name": name, "placement": placement, "list_blocks": list_blocks, "all_blocks": all_blocks}
                ),
            )
        )

    def update(
        self,
        footer_id: str,
        *,
        name: str | t.Unset = t.UNSET,
        placement: str | t.Unset = t.UNSET,
        list_blocks: Sequence[Any] | t.Unset = t.UNSET,
        all_blocks: Sequence[Any] | t.Unset = t.UNSET,
        revision: int,
    ) -> dict[str, Any]:
        """Change a footer and the emails that use it."""
        return self._t.execute(
            calls.generic(
                "PATCH",
                f"/footers/{calls.segment(footer_id)}",
                body=calls.only(
                    {
                        "name": name,
                        "placement": placement,
                        "list_blocks": list_blocks,
                        "all_blocks": all_blocks,
                        "revision": revision,
                    }
                ),
            )
        )

    def delete(self, footer_id: str) -> dict[str, Any]:
        """Delete a footer."""
        return self._t.execute(calls.generic("DELETE", f"/footers/{calls.segment(footer_id)}"))

    def set_default(self, footer_id: str) -> dict[str, Any]:
        """Make a footer the organization's default."""
        return self._t.execute(calls.generic("POST", f"/footers/{calls.segment(footer_id)}/default"))


class Assets:
    """Images for emails."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self, *, limit: int | None = None, offset: int | None = None) -> builtins.list[dict[str, Any]]:
        """Page the image library, newest first."""
        return self._t.execute(calls.generic("GET", "/assets", query=calls.query({"limit": limit, "offset": offset})))

    def upload(self, *, name: str, alt: str, data: str) -> dict[str, Any]:
        """Upload an image, prepared for email."""
        return self._t.execute(
            calls.generic("POST", "/assets", body=calls.only({"name": name, "alt": alt, "data": data}))
        )

    def update(self, asset_id: str, *, name: str | t.Unset = t.UNSET, alt: str | t.Unset = t.UNSET) -> dict[str, Any]:
        """Change an image's name or alt text."""
        return self._t.execute(
            calls.generic("PATCH", f"/assets/{calls.segment(asset_id)}", body=calls.only({"name": name, "alt": alt}))
        )

    def delete(self, asset_id: str) -> dict[str, Any]:
        """Remove an image from the library."""
        return self._t.execute(calls.generic("DELETE", f"/assets/{calls.segment(asset_id)}"))


class SendingAddresses:
    """The addresses a list can send from."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> builtins.list[dict[str, Any]]:
        """The addresses Prawnwire sends from."""
        return self._t.execute(calls.generic("GET", "/sending-addresses"))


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
        self.templates = Templates(self._t)
        self.events = Events(self._t)
        self.segments = Segments(self._t)
        self.forms = Forms(self._t)
        self.goals = Goals(self._t)
        self.folders = Folders(self._t)
        self.campaigns = Campaigns(self._t)
        self.flows = Flows(self._t)
        self.newsletters = Newsletters(self._t)
        self.themes = Themes(self._t)
        self.components = Components(self._t)
        self.footers = Footers(self._t)
        self.assets = Assets(self._t)
        self.sending_addresses = SendingAddresses(self._t)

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
