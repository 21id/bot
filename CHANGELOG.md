# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Staff accounts without a School 21 login: they join by an invite link, are left out of inline search and platform refresh, and never get letters at the student domain.
- Messages written on the web can carry one image, sent as a photo with the text as its caption.
- Essential broadcasts: a student Telegram cannot reach gets one email to the school address, at most `ESSENTIAL_EMAIL_DAILY_LIMIT` (200) a day.
- App messages and moderated cards can carry an image, also shown to the moderator.
- An official card from the administration reaches everyone under a header naming who sent it.
- Messages apps queue for moderation: the moderator (`MODERATION_ADMIN_ID`) approves or rejects them in Telegram, approved ones reach a student, tribe or wave, and the author is told the decision.
- Invitations an administrator resends from the web; every invitation letter is kept for 30 days.
- Broadcasts carry rows of link and mini-app buttons with styles and custom emoji.
- Sign in to the web with Telegram by a link: the bot shows the request, asks for the number shown on the page and passes on the School 21 nickname. "This was not me" ends that sign-in; from the student's connected Telegram it also signs out everywhere, takes back what was added since and reports when done.
- Join check: a private question with buttons, per chat (`/captcha on|off`).
- `/warn`, `/unwarn`, `/warns`, `/resetwarns`, with `/warnlimit` and `/warnaction`.
- `/newlink`, `/links`, `/revokelink`: filtered private links whose Telegram invite only the bot shows.
- Messages written on the web reach campuses and waves in each student's language with an optional button; cancel, Telegram limits, restarts and blocked bots are respected, and sign-in notices go first.
- Default messages for new students, in order, after registration (at most five), and a test copy to the administrator.
- A notice to the student when an administrator changes identity data or removes sign-in methods.
- Links to the web pages for messages and students in `/admin`.
- `/find` (with `/search` as an alias) by nickname or stored @username, with Open profile, Notify and Ask for contact; command menus per language and chat type.
- Search finds every registered student, by nickname, Telegram ID, @username, reply or a chosen contact (`/find` alone in a private chat); sharing settings and blocks only hide contacts.
- Notifications say who is looking and from which community, with buttons to confirm they were seen, share a contact, report mass notifications and block. Three distinct reporters in 24 hours pause the sender and alert the administrator.
- Delivery of web-queued notifications, messages sent by apps in a student's name, and new sign-in notices; blocks, pauses and a blocked bot are respected.
- Contact visibility and app notice settings in the bot, shared with the web app.
- Registration ends with a button for photo, contacts and card.
- Student platform data (campus, wave, track) is refreshed on join and by admin request from the web.
- Sign-in pushes show the app, permissions, IP and place, with allow or decline in Telegram.
- Mass forward in `/admin` (bot administrator only): send or forward a message, review the recipient count, confirm with a one-time button, and get a delivery report (delivered, unreachable, failed, rate-limit pauses). One run at a time.
- Telegram owner attachment for community management, student membership history, and Telegram-derived community managers.
- Queued moderation and announcements with former-member consent, and ID card refresh after Telegram migration.
- Student verification and migration audit events, with pending challenge cancellation.
- Auth channel with auth-api over signed Redis Streams: push-approve with number match and OTP delivery for 21ID OAuth login.
- `AGENTS.md`, `CODESTYLE.md` and `SECURITY.md`.
- Owner-created mass-invite links with school email verification and optional welcome messages.
- Community UUIDs on student profiles, automatic group discovery when the bot joins, and private chat administration at `/admin`.
- Notification request history and temporary sending or receiving restrictions through `/notification_pause`.
- Communities are public or private: the list also shows students the private ones (🔒) they are in or run, and a private Telegram link is shown only to members, the owner and managers.
- App messages are on unless the student turns them off; an earlier off is kept.
- A 21ID Web button in the main menu.
- Student web onboarding with school email verification and optional Telegram linking.
- Telegram invitations to test student apps, with accept and decline buttons.
- Unit and integration test jobs and expanded CodeQL coverage in GitHub Actions.

### Changed
- ID cards and search results show one "Open student profile" button and no longer link the Telegram account. Buttons on older messages keep working and also send the finder the student's profile.
- Shorter texts in all five languages, in the recipient's language; support goes through `/help` instead of a personal account.
- A join is welcomed once, in the student's language.
- `/set_join_link` accepts only `https://t.me/` usernames and invites, and refuses an invite for a public community.
- The bot receives Telegram updates through a webhook instead of long polling. It requires `WEBHOOK_BASE_URL` (HTTPS), `WEBHOOK_SECRET_TOKEN` and `WEBHOOK_LISTEN_PORT`; the webhook is re-registered on every start. See `docs/webhook.md`.

### Fixed
- The production compose file passes the webhook variables and port.

### Security
- Webhook secret rotation: set `WEBHOOK_SECRET_TOKEN_PREVIOUS` to keep accepting the old secret while Telegram switches to the new one; secrets are validated and compared in constant time.
- Bind registration codes to the intended student and consume verification attempts atomically.
- Raised the minimum patched versions of dnspython and Black.
- Required a school email OTP before mass-invite redemption and guarded account linking against concurrent verification.
- Apply Debian security updates for OpenSSL, Zstandard and shadow-utils in runtime image builds.
