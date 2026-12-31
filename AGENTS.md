# AGENTS.md

Guidance for coding agents (Claude Code and others) working in this repository.
Code style lives in [CODESTYLE.md](CODESTYLE.md) — read it before writing code.

## What 21ID is

21ID is an open-source identity system for **School 21** students (built by the
Tashkent and Samarkand campus students). It confirms that a Telegram user is a real
School 21 student by:

1. looking the nickname up in the **School 21 Platform API**, then
2. verifying ownership via a one-time code sent to `{nickname}@student.21-school.ru`.

Verified students can join community Telegram chats (join requests are approved
automatically according to each chat's policy), search peers, notify them and
invite unregistered peers.

**Roadmap** — keep these in mind when designing changes:
- more verification methods (e-mail **+ Face ID**) — the backend has a pluggable
  verification layer (`app/domain/verification/`), the bot UI exposes e-mail only;
- 21ID as an **OAuth server** for outside websites — the user's identity is the
  Mongo `_id`, Telegram is just one linked account. Don't couple domain logic to
  `telegram_id`.

This repo is the Telegram bot. Sibling repos: `../auth-api`, `../21face`.

## Stack

Python 3.14 · aiogram 3 (webhook, Redis FSM storage) · MongoDB via Motor · Redis ·
aiosmtplib (Brevo SMTP relay, port 587 STARTTLS) + Jinja2 templates · Pydantic v2 ·
sentry-sdk → **Bugsink** for errors · Docker (non-root), GHCR.

## Layout

```
app/
  __main__.py          env validation, sentry init → bootstrap() → bot.main()
  bootstrap.py         builds infra → repos → services; returns Container (DI)
  bot/                 Telegram layer only (aiogram)
    bot.py             Dispatcher, middlewares, RedisStorage (TTL), webhook, shutdown
    i18n/              I18nCore (loads locales/*.json), I18nMiddleware (+ db_user)
    locales/           en, ru, uz (old Latin), uz_new (new Latin), tg — same keys everywhere
    middlewares/       ErrorMiddleware (Sentry + one admin message + user UUID)
    filters/           UserExists, UserVerified, IsAdmin
    routers/
      default/         /cancel, no-op callbacks
      user/            private chat: registration, approve_join, menu, search,
                       invite, migration, language
      chat/            groups: join (welcome/ID card), admins (/base_create, …)
    utilities/         reply_edit.answer, message_split
  domain/              models + thin services (user, chat, campus, verification)
  infrastructure/      mongodb (client, repositories, migrations), s21 API client,
                       mailer, verification providers
  utilities/           random (OTP generators)
  tests/               unit/ and integration/ (testcontainers)
scripts/               build.sh, test.sh
```

Feature folder pattern under `routers/`: `router.py` (+ `register_filters()`),
`callback.py`, `states.py`, `handlers/*.py`, `keyboard(s)/*.py`.

## Key flows

- **Registration**: `/start` → nickname (`^[A-Za-z]{1,8}$`) → S21 API lookup →
  e-mail OTP (rate-limited) → code check (10 attempts) → user verified; pending chat
  join request approved/declined by chat policy (core / intensive).
- **Account migration**: nickname already bound to another Telegram → migration OTP
  to the old account (DM, falls back to e-mail) → on success the account moves, the
  old account is notified. Also a menu flow with 3 confirmations.
- **Invite**: inline search finds an unregistered S21 student → invite e-mail with a
  deeplink OTP (expires in 7 days). Invited-but-unregistered users are treated as
  **non-existent** in search, mentions and notifications.
- **Errors**: `ErrorMiddleware` catches everything; users only ever see
  `BaseError.client_message` or a generic text plus the error UUID.

## Commands

```bash
uv sync --locked
python -m app                                       # needs env vars, see materials/.env.sample
docker compose -f docker-compose.dev.yml up -d      # Bugsink + Mongo + Redis for dev
scripts/test.sh                                     # all tests
scripts/test.sh unit | integration | <module>       # subset
flake8 app && black --check app && mypy app
```

Other scripts: `scripts/dev.sh` (loads `dev.env`, starts compose, runs the bot),
`scripts/style_check.sh` (black + flake8 + mypy, black rewrites files),
`scripts/test.prod.sh` (runs with `prod.env`), `scripts/build.sh` (interactive
podman/docker image build; the maintainer edits it by hand — do not touch).

Python 3.14, mypy strict (`mypy.ini`). Dependencies are pinned in
`pyproject.toml` and locked with hashes in `uv.lock` (`uv lock` after a change).

Required env vars are listed in `materials/.env.sample` (`BOTAPI_TOKEN`,
`ADMIN_ID`, `MONGO_*`, `REDIS_*`, `S21API_*`, `SMTP_*`, `TEMPLATES_BASEDIR`,
optional `SENTRY_DSN`, `ENVIRONMENT`, and the webhook variables in
[docs/webhook.md](docs/webhook.md)).

## Layering

Dependencies point inward: `app/bot` (aiogram, Telegram only) → `app/domain`
(models + thin services, no aiogram) ← `app/infrastructure` (Mongo/Motor, Redis,
S21 API, mailer, providers, auth channel). Wiring happens only in
`app/bootstrap.py` (Container). Handlers stay thin: parse, call a service, reply.
Domain code never imports `aiogram` or depends on `telegram_id` semantics.

## Auth channel (21ID OAuth login)

Ory Hydra is the OAuth/OIDC server; `../auth-api` runs login/consent and talks to
this bot over Redis Streams, HMAC-signed with `AUTH_CHANNEL_SECRET`. Frozen contract:
[../auth-api/docs/contracts/bot-auth-channel.md](../auth-api/docs/contracts/bot-auth-channel.md)
— do not change it from this repo.
- Consumer (stream reader, signature/expiry checks, XACK): `app/infrastructure/auth_channel/`.
- Telegram UI (push-approve with number match, OTP delivery, callbacks `aa:*`):
  router `app/bot/routers/user/auth_approve/`.
- Public OIDC `sub` = User `_id` hex. Users are onboarded only via the bot.
- Never log codes, signatures or PII from channel messages.

## Git

Work off `develop`; `main` is releases. Feature branches from `develop`
(`feat/...`, `fix/...`), Conventional Commits (`feat:`, `fix:`, `docs:`,
`refactor:`, `test:`, `chore:`). **Agents do not commit or push unless asked.**
Keep `CHANGELOG.md` `[Unreleased]` updated.

## Rules for changes

- Follow [CODESTYLE.md](CODESTYLE.md): smallest diff, no new abstractions without
  precedent, same density as neighbouring handlers.
- Every new user-facing string → all five locale files (`en`, `ru`, `uz`, `uz_new`, `tg`), same placeholders.
- DB schema/data change → new migration in `app/infrastructure/mongodb/migrations/`.
  Migration 001 refuses to run when duplicate nicknames/telegram_ids exist — fix
  data by hand.
- Errors go to `sentry_sdk`, never `print`/`logging`; no PII in events.
- Anything that sends e-mail or messages to a third party must be rate-limited via
  Redis (`rl:*` keys, `SET NX EX`).
- Nicknames: ASCII letters only, 1–8 chars; workstation location is not sensitive.

## Brand

Brand: any logo, colour or font (images, cards, messages) follows `../brand/BRAND.md`. In running text write "21ID".

## Security (check before finishing)

Read the checklist at the top of `../brand/security/RULES.md` and confirm your change meets it, then run `bash ../brand/security/check.sh .`. Name any rule you could not meet in your report.

## CodeGraph

For structural questions (how something works, who calls it, what a change breaks), start with CodeGraph, run from this repository's root:

- `codegraph explore "<question or symbol names>"`: relevant source and call paths
- `codegraph query <name>`: find symbols (`--kind`, `--limit`, `--json`)
- `codegraph node <symbol>` or `codegraph node -f <file>`: one symbol with its callers and callees, or one file with its dependents
- `codegraph callers <symbol>` and `codegraph impact <symbol>`: who calls it, what a change affects
- `codegraph affected <changed files>`: test files affected by a change

Run `codegraph sync` after editing. If there is no index, run `codegraph init --yes .`. Use grep or LSP instead when you already know the target, or when CodeGraph is not installed.
