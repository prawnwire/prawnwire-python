# prawnwire

The official Python client for the [Prawnwire](https://prawnwire.com) email API. A sync client and an async
client, fully typed, one dependency ([httpx](https://www.python-httpx.org/)), Python 3.9 and newer.

```sh
pip install prawnwire
# or: uv add prawnwire
```

## Send an email

Create an API key in the Prawnwire console with the `email:send` scope. Send from an address on one of your
verified domains.

```python
from prawnwire import Prawnwire

prawnwire = Prawnwire()  # reads PRAWNWIRE_API_KEY, or pass the key: Prawnwire("pw_live_...")

sent = prawnwire.emails.send(
    from_="Ada <ada@example.com>",  # from_ because `from` is a Python keyword
    to="grace@example.org",  # or ["grace@example.org", "linus@example.org"]
    subject="Welcome",
    text="Hi Grace, welcome aboard.",
    html="<p>Hi Grace, welcome aboard.</p>",
    tag="welcome",
    metadata={"plan": "pro"},
    attachments=[{"filename": "guide.pdf", "content": pdf_bytes, "content_type": "application/pdf"}],
)
print(sent["message_id"], sent["submitted_at"])
```

A message needs `from_`, at least one `to`, and `text`, `html` or both. The other arguments are `cc`, `bcc`,
`reply_to`, `headers` (a dict, or a list of `(name, value)` pairs), `track_opens` and `message_stream`
(`"outbound"` or `"broadcast"`). Attachment `content` is a base64 string or `bytes`. Several addresses are
sent comma separated, so put a display name that contains a comma in quotes: `'"Doe, Jane" <jane@example.org>'`.

Results are plain dictionaries with snake_case keys, typed as `TypedDict`s (see `prawnwire.types`). A key the API
leaves out is left out, and a `null` is `None`. Fields the API adds later are kept, and enum-like values such as
`status` are plain strings, so a new value never breaks an old release.

Use the client as a context manager, or call `close()`, to release its connections:

```python
with Prawnwire() as prawnwire:
    me = prawnwire.me()
```

## Async

`AsyncPrawnwire` has the same methods as coroutines.

```python
import asyncio
from prawnwire import AsyncPrawnwire


async def main() -> None:
    async with AsyncPrawnwire() as prawnwire:
        sent = await prawnwire.emails.send(from_="ada@example.com", to="grace@example.org", text="Hi")
        print(sent["message_id"])


asyncio.run(main())
```

## Send a batch

`emails.send_batch` sends up to 500 messages in one request and returns one result per message, in order. A
message the API refuses does not raise; check `ok`.

```python
results = prawnwire.emails.send_batch(
    [
        {
            "from_": "Ada <ada@example.com>",
            "to": user_email,
            "subject": "Your weekly summary",
            "text": summary_for(user_email),
        }
        for user_email in user_emails
    ]
)

for user_email, result in zip(user_emails, results):
    if result["ok"]:
        print(user_email, result["message_id"])
    else:
        print(user_email, result["error_code"], result["message"])
```

## Send with a template

Write a template once, then send it with the values for each message.

```python
prawnwire.templates.create(
    name="Receipt",
    alias="receipt",
    subject="Receipt {{receipt_id}}",
    html_body="<p>Hi {{name}}, thanks for your order.</p>",
)

result = prawnwire.emails.send_with_template(
    from_="Northwind <billing@example.com>",
    to="ada@example.com",
    template_alias="receipt",  # or template_id=7
    template_model={"name": "Ada", "receipt_id": "R-7"},
)
print(result["message_id"])
```

`send_with_template` takes the arguments of `send` except `subject`, `html` and `text`, plus `template_id` or `template_alias` and
`template_model`. The keys of `template_model` are yours and are never renamed. A value the template writes outside any section is
required: leave it out and the call raises `PrawnwireError` with code `1120`. `send_batch_with_templates(messages)` sends up to 500
and returns one result per message, like `send_batch`. `AsyncPrawnwire` has the same methods.

`templates.list`, `get`, `edit`, `delete`, `stats` and `validate` manage templates and need the `templates` scope.

## Other methods

| Call | Does | Key scope |
|---|---|---|
| `me()` | The organization and key you are authenticated as | none |
| `emails.list(count, offset, status, recipient, from_email, tag, subject, from_date, to_date, message_stream)` | Page of sent and queued messages: `{"total_count", "messages"}` | `email:read` |
| `emails.get(id)` | One message with bodies and delivery `events` | `email:read` |
| `suppressions.list(reason, origin, from_date, to_date, email_address)` | Addresses the organization will not send to | `email:read` |
| `suppressions.create(addresses)` / `suppressions.delete(addresses)` | Suppress or reactivate addresses | `email:send` |
| `domains.list()`, `members.list()`, `plans.list()` | Domains, members, public plans and prices | `domains:read`, `members:read`, none |
| `contacts.upsert(...)`, `contacts.list(...)`, `contacts.recent(event=...)`, `contacts.get(id)` | Newsletter contacts | `contacts:read`, `contacts:write` (upsert) |
| `contacts.add_tag(email=, tag=)` / `contacts.remove_tag(email=, tag=)` | Tag a contact | `contacts:write` |
| `lists.list()`, `fields.list()`, `tags.list()` | Mailing lists, custom fields, tags with counts | `contacts:read` |
| `hooks.create(event=, target_url=)` / `hooks.delete(hook_id)` | Webhooks for contact events | `contacts:write` |

Date arguments take a `datetime` (written as UTC ISO 8601; a naive one is read as local time) or a string, which
is sent unchanged. In `contacts.upsert`, leave `name` out to keep it, or pass `name=None` to send `null`.

## Events, audiences and campaigns

The rest of the Newsletters API has one attribute each, on both clients. Arguments and results use snake_case. Documents you write
(`blocks`, `steps`, `criteria`, `fields`, `properties`) keep their own names. A call returns the object the API sent, without its `data` wrapper.

| Attribute | Methods |
|---|---|
| `events` | `send`, `batch`, `names`, `declare` |
| `contacts` | `batch`, `delete`, `suppression`, `suppression_remove`, plus the methods above; a contact is also found by `user_id` |
| `lists`, `fields` | `get`, `create`, `update`, `delete`, `set_footer`; `fields.create`, `fields.delete` |
| `segments`, `forms`, `goals` | `list`, `create`, `update`, `delete`; `segments.count` |
| `folders` | `list`, `create`, `rename`, `delete`, `move` |
| `campaigns` | `list`, `create`, `get`, `update`, `duplicate`, `submit`, `schedule`, `pause`, `resume`, `cancel`, `report`, `attach_goal` |
| `flows` | `list`, `create`, `get`, `update`, `duplicate`, `turn_on`, `turn_off`, `pause`, `resume`, `stop`, `backfill`, `report` |
| `newsletters` | `render`, `check`, `test` |
| `themes`, `footers`, `components`, `assets` | `list`, `create`, `update`, `delete`, plus `set_default`, `get` and `upload` where they apply |
| `sending_addresses` | `list` |
| `suppressions` | `settings`, `update_settings` |

```python
prawnwire.events.send(name="plan_upgraded", user_id="usr_42", properties={"plan": "pro"}, idempotency_key="evt-1")
campaign = prawnwire.campaigns.get(campaign_id)
```

## Agent mailboxes

Give an AI agent or a test runner a mailbox of its own on your verified domain. Create a key with the
`agent_mailboxes` scope in the Prawnwire console (it creates mailboxes and uses the ones it created;
`agent_mailboxes:all` uses every one in the organization). See the
[agent mailbox docs](https://docs.prawnwire.com/agents/overview/) for kept and throwaway mailboxes, limits and rules.

```python
from datetime import datetime, timezone

# A throwaway mailbox for a sign-up test: it only receives, and deletes itself after an hour.
started_at = datetime.now(timezone.utc)
mailbox = prawnwire.agent_mailboxes.create(
    local_part="walk-3",
    domain="example.com",
    name="Sign-up walk 3",
    kind="throwaway",
    expires_in=3600,
)

# ...trigger the email to mailbox["address"], then read what arrived:
page = prawnwire.agent_mailboxes.messages.list(mailbox["address"], since=started_at)
mail = prawnwire.agent_mailboxes.messages.get(mailbox["address"], page["messages"][0]["id"])
print(mail["links"])  # [{"url": ..., "text": ...}]

# A kept mailbox can send and answer in a thread:
prawnwire.agent_mailboxes.messages.send(
    "support-agent@example.com",
    to="ada@example.com",
    text="Thanks, we are looking into it.",
    reply_to_message_id=mail["id"],  # the API's reply_to; it is not a Reply-To header
)
```

| Call | Does |
|---|---|
| `agent_mailboxes.create(local_part, domain, name, kind, expires_in, mailbox_key)` | Create a kept or throwaway mailbox, with a mailbox key if `mailbox_key={...}` is given |
| `agent_mailboxes.list(limit, cursor)` | The mailboxes the key may use: `{"mailboxes", "next_cursor"}` |
| `agent_mailboxes.get(address)`, `.update(address, name, expires_in)`, `.delete(address)` | One mailbox, rename or re-expire, queue deletion |
| `agent_mailboxes.create_key(address, access, days, name)` | A `pwmk_` key for hosted MCP and the `prawnwire` command |
| `agent_mailboxes.get_policy(address)`, `.update_policy(address, ...)`, `.replace_rules(address, inbound, outbound)` | Caps, pause switch, allow and block lists |
| `agent_mailboxes.messages.list(address, since, to, from_, subject, limit, cursor)` | Inbox and Junk, newest arrival first |
| `agent_mailboxes.messages.get(address, id)` | One message with `text`, `html`, `links` and `attachments` |
| `agent_mailboxes.messages.send(address, to, cc, bcc, subject, text, html, reply_to_message_id)` | Send, or reply in a thread |
| `agent_mailboxes.messages.download_attachment(address, id, attachment_id)` | `{"content": bytes, "content_type", "filename"}` |
| `agent_mailboxes.messages.move(address, id, folder)`, `.set_labels(address, id, add, remove)` | Move to `inbox`, `archive`, `trash` or `junk`; add and remove labels |
| `agent_mailboxes.threads.list(address, limit, cursor)`, `.get(address, thread_id)` | Conversations |
| `agent_webhooks.create(url, events, description)` | Add an endpoint; the `secret` is in this answer only |
| `agent_webhooks.list()`, `.get(id)`, `.delete(id)` | Read and delete endpoints |
| `agent_webhooks.deliveries(id, limit, offset)`, `.test(id)`, `.resend(id, delivery_id)` | The delivery log, a test event, a resend |

`create` returns a `mailbox_key` entry only when you asked for a key: the key, or `None` when it could not be made.
A moved message gets a new id; `messages.move` returns it.

## Webhooks

Prawnwire POSTs signed events to your endpoint with a `Prawnwire-Signature` header. Verify it against the raw
request body, before any JSON parsing, with the endpoint secret (`whsec_...`):

```python
from prawnwire import verify_webhook_signature


# Flask example; any framework works as long as you pass the raw body.
@app.post("/webhooks/prawnwire")
def webhook():
    if not verify_webhook_signature(request.get_data(), request.headers.get("Prawnwire-Signature", ""), SECRET):
        return "", 400
    event = request.get_json()
    ...
    return "", 204
```

`verify_webhook_signature(payload, header, secret, tolerance_seconds=300, now=None)` returns `True` or `False`
and never raises on bad input. It rejects a signature older or newer than the tolerance, and compares in
constant time.

## Errors

Every failure is a `PrawnwireError`:

```python
from prawnwire import PrawnwireError

try:
    prawnwire.emails.send(from_="ada@example.com", to="grace@example.org", text="Hi")
except PrawnwireError as error:
    print(error.status, error.code, error.message)
    if error.status == 429:
        wait = error.retry_after or 60  # you decide whether and when to try again
    else:
        raise
```

| Attribute | Meaning |
|---|---|
| `status` | HTTP status. `0` when there was no response. |
| `code` | The API's string code (`"unauthorized"`, `"daily_cap"`), the Postmark error code as an `int` (`10` invalid key, `300` invalid message, `400` From domain not verified, `405` daily limit, `406` all recipients suppressed, `701` message not found), or a client code. |
| `retry_after` | Seconds to wait, from `Retry-After` on a 429, else `None`. |
| `__cause__` | The underlying exception for `network_error` and `timeout`. |

Client codes: `missing_api_key`, `network_error`, `timeout`, `invalid_response` (a 2xx that is not the expected
JSON) and `http_error` (an error answer that is not the API's JSON). The client never retries on its own: a send
has no idempotency key, so a retry after a timeout could send the mail twice.

## Test keys

A key that starts with `pw_test_` runs every check a live key does and answers like a real send, with a
`message_id`, but queues nothing and counts toward no limit. Use it in CI and local development. Test-key
message ids do not exist in activity, so `emails.get` on one raises code `701`.

## Options

```python
Prawnwire(
    api_key=None,  # default: the PRAWNWIRE_API_KEY environment variable
    base_url="https://api.prawnwire.com/v1",
    timeout=30.0,  # seconds for the whole exchange; 0 turns it off
    http_client=None,  # your own httpx.Client (httpx.AsyncClient for AsyncPrawnwire)
)
```

The client is safe to share between threads. The API key is never logged, printed or put in an error. With the
sync client the timeout bounds every wait on the network and the time between chunks of the answer; the async
client bounds the whole exchange.

## The API

Prawnwire's send API is Postmark-compatible: same paths under `https://api.prawnwire.com/v1`, same field names,
same error codes. This package maps it to snake_case. See the
[Postmark Email API](https://postmarkapp.com/developer/api/email-api) for the wire format.

## License

MIT
