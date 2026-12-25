# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Mass forward in `/admin` (bot administrator only): send or forward a message, review the recipient count, confirm with a one-time button, and get a delivery report (delivered, unreachable, failed, rate-limit pauses). One run at a time.
- Telegram owner attachment for community management, student membership history, and Telegram-derived community managers.
- Queued moderation and announcements with former-member consent, and ID card refresh after Telegram migration.
- Student verification and migration audit events, with pending challenge cancellation.
- Auth channel with auth-api over signed Redis Streams: push-approve with number match and OTP delivery for 21ID OAuth login.
- Agent-development docs: `AGENTS.md`, architecture, ADRs, `mise.toml`, `.editorconfig`, CONTRIBUTING, SECURITY.
- Owner-created mass-invite links with school email verification and optional welcome messages.
- Community UUIDs on student profiles, automatic group discovery when the bot joins, and private chat administration at `/admin`.
- Notification request history and temporary sending or receiving restrictions through `/notification_pause`.
- A 21ID Web button in the main menu.
- Student web onboarding with school email verification and optional Telegram linking.
- Telegram invitations to test student apps, with accept and decline buttons.
- Unit and integration test jobs and expanded CodeQL coverage in GitHub Actions.

### Changed
- The bot receives Telegram updates through a webhook instead of long polling. It requires `WEBHOOK_BASE_URL` (HTTPS), `WEBHOOK_SECRET_TOKEN` and `WEBHOOK_LISTEN_PORT`; the webhook is re-registered on every start. See `docs/webhook.md`.

### Fixed
- `/search <nickname>` in a forum topic returned the topic creator: an explicit argument now wins over a reply, and the topic's root message no longer counts as one.
- `/search` no longer fails on malformed or oversized Telegram IDs.
- `/allow_intensive` and `/allow_core` accept `false`; `/manual_mention` ignores nickname case and explains its usage; `/set_id_topic` reports an unregistered chat.
- The verification button is sent for groups whose title is long or contains `:`.
- A pending join request is processed after an account migration by code.
- The language chosen before registration is kept after it.
- Students whose invitation has expired can be invited again from inline search.

### Security
- Webhook secret rotation: set `WEBHOOK_SECRET_TOKEN_PREVIOUS` to keep accepting the old secret while Telegram switches to the new one; secrets are validated and compared in constant time.

- Bind registration codes to the intended student and consume verification attempts atomically.

- Raised the minimum patched versions of dnspython and Black. Existing aiohttp, certifi and PyMongo pins already satisfy the dependency alert thresholds.
- Required a school email OTP before mass-invite redemption and guarded account linking against concurrent verification.
- Apply Debian security updates for OpenSSL, Zstandard and shadow-utils in runtime image builds.
