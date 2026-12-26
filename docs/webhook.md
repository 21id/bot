# Webhook and administration

A reverse proxy terminates HTTPS and forwards to the bot (`python3 -m app`, port 8080 in
the image).

| Variable | Value |
| --- | --- |
| `WEBHOOK_BASE_URL` | Public HTTPS address; the path is `/telegram/webhook` |
| `WEBHOOK_SECRET_TOKEN` | 32-256 characters of `A-Za-z0-9_-` |
| `WEBHOOK_LISTEN_PORT` | Port to listen on |
| `WEBHOOK_LISTEN_HOST` | Optional, `0.0.0.0` by default |
| `WEBHOOK_SECRET_TOKEN_PREVIOUS` | Optional, only during rotation |

The bot registers its webhook with Telegram on every start (`set_webhook` with
`WEBHOOK_BASE_URL` + `/telegram/webhook`, the secret token and the used update
types), so URL and secret changes apply on restart. Pending updates are kept.
Requests whose `X-Telegram-Bot-Api-Secret-Token` header matches neither the
current nor the previous secret are rejected. `/healthz` answers `ok`.

## Replace the Bot API token (`BOTAPI_TOKEN`)

The token and the webhook secret are independent: changing one does not require
changing the other. The web-app verification keys (`MINI_KEY`, `WIDGET_KEY`) are derived from the token and must always be regenerated.

1. In @BotFather run `/revoke` (same bot) or `/newbot` (a different bot) and copy the new token.
2. Set `BOTAPI_TOKEN` in the bot environment (`prod.env`/secret store). Nothing else in the bot reads the token.
   **Required on every token change:** regenerate `MINI_KEY` and `WIDGET_KEY` with `python3 -m web21.keys` in `web-app` (see `web-app/web21/keys.py`; they are derived from the bot token) and redeploy the web-app with the new values. Until then Mini App and Login Widget verification fails.
3. Restart the bot (`python3 -m app`, listening on `WEBHOOK_LISTEN_HOST`:`WEBHOOK_LISTEN_PORT`, 8080 in the image). On start it calls `set_webhook` with the new token, so the webhook moves to the new token's bot.
4. Check `GET /healthz` returns `ok` and send `/start` to the bot.
5. If the bot **username** changed (a new bot), also update `BOT_USERNAME` in the web-app environment and redeploy it. `auth-api` and the portal do not use `BOTAPI_TOKEN`; `AUTH_CHANNEL_SECRET` is unrelated and stays unchanged.
6. A revoked token stops working immediately, so the bot is down between `/revoke` and the restart. Never put the token in logs, issues or commits.

## Rotate `WEBHOOK_SECRET_TOKEN`

1. Generate a new value: `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`.
2. Set `WEBHOOK_SECRET_TOKEN_PREVIOUS` to the old value and `WEBHOOK_SECRET_TOKEN` to the new one.
3. Restart the bot (`python3 -m app`; env names exactly as above). It registers the new secret; in-flight updates signed with the old one are still accepted.
4. After the restart is healthy, remove `WEBHOOK_SECRET_TOKEN_PREVIOUS` and restart again.

Never put secret values in logs, issues or commits.

## Mass forward

The administrator (`ADMIN_ID`) opens `/admin` in a private chat, chooses **Mass forward**
and sends the message. The bot shows how many students with linked Telegram will get it
and sends after **Send to all**; `/cancel` leaves. The report lists delivered,
unreachable and failed recipients. Only one mass forward runs at a time.
