# Security Policy

## Reporting a vulnerability

Report vulnerabilities privately via GitHub Security Advisories ("Report a vulnerability" on the Security tab). Do not open public issues for security problems. If private reporting is unavailable, email <alex@sayfi.uz>. Expect an acknowledgement within 7 days.

## Notes for operators

- Never commit `BOTAPI_TOKEN`, `SMTP_*`, `S21API_*` or `AUTH_CHANNEL_SECRET`; rotate the bot token via @BotFather if leaked.
- `AUTH_CHANNEL_SECRET` (≥32 bytes) must match auth-api; the bot drops messages with a bad signature or past `expires_at`.
- No PII in Sentry events or logs.

- The shared mass-invite link selects eligible nicknames. Each student must also verify ownership of their school email.
- Notification request history contains internal 21ID user IDs and outcomes. Restrict database access to operators.
