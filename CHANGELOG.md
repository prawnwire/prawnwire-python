# Changelog

All notable changes to this package are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the package follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-11

### Added

- `Prawnwire` (sync) and `AsyncPrawnwire` clients, fully typed, with `py.typed`. Python 3.9 and newer; the only
  dependency is `httpx`.
- All 46 operations of the API: `me`, `emails`, `suppressions`, `domains`, `members`, `plans`, `contacts`, `lists`,
  `fields`, `tags`, `hooks`, `agent_mailboxes` (with `messages` and `threads`) and `agent_webhooks`.
- snake_case arguments and `TypedDict` results; unknown response fields and unknown enum values are accepted.
- `PrawnwireError` with `status`, `code` (an `int` or a `str`), `message` and `retry_after`, for both error shapes
  of the API, network failures (`network_error`) and timeouts (`timeout`).
- `verify_webhook_signature` for the `Prawnwire-Signature` header.
- A `User-Agent` of `prawnwire-python/<version>` on every request. The client never retries and never logs the
  API key.
