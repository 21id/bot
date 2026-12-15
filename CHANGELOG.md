# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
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

### Security

- Bind registration codes to the intended student and consume verification attempts atomically.

- Raised the minimum patched versions of dnspython and Black. Existing aiohttp, certifi and PyMongo pins already satisfy the dependency alert thresholds.
- Required a school email OTP before mass-invite redemption and guarded account linking against concurrent verification.
- Apply Debian security updates for OpenSSL, Zstandard and shadow-utils in runtime image builds.
