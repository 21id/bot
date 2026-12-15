![GIF of 21ID logo with 360 Spinning animation](./misc/images/21id.gif)

# 21ID Telegram Bot
[21ID Telegram bot](https://t.me/id_21bot) is 21ID interface in Telegram, to 
register and verify students, allowing community admins to add verified students to 
their chats and students to search and contact each other (via in-bot notification 
system)  


### About 21ID
21ID is an identification system, developed by Tashkent and Samarkand campus 
students - to make process of finding other peers and joining School 21 communities 
easier


## Administration

The bot administrator (`ADMIN_ID`) opens `/admin` in a private chat. **Mass
forward** asks for a message to send to every student with linked Telegram,
shows the recipient count and sends only after the one-time **Send to all**
confirmation. Use `/cancel` to leave the flow. The final report lists delivered,
unreachable and failed recipients. Only one mass forward runs at a time.

## Webhook deployment

The bot serves Telegram updates over HTTPS via a reverse proxy at
`WEBHOOK_BASE_URL` + `/telegram/webhook` and exposes `/healthz`. Required
environment: `WEBHOOK_BASE_URL`, `WEBHOOK_SECRET_TOKEN` (32-256 chars of
`A-Za-z0-9_-`), `WEBHOOK_LISTEN_PORT` (8080 in the image); optional
`WEBHOOK_LISTEN_HOST` (default `0.0.0.0`) and `WEBHOOK_SECRET_TOKEN_PREVIOUS`.
Start with `python3 -m app` (the image's `CMD`; it exposes port 8080).
Bot API token (`BOTAPI_TOKEN`) replacement and webhook secret rotation are
separate procedures, described in [docs/webhook.md](./docs/webhook.md).

## Contributing
We'd love for you to create pull requests from the development branch (develop). 
Latest releases are created from the main branch.


## Contact us
- [21ID Telegram Channel](https://t.me/ident21)
- [21ID GitHub Organization](https://github.com/21id)
- [Aleksey aka. megaplov aka. (daemonpr)](https://t.me/megaplov)
- [Emil aka. lunnaholy (kristana)](https://t.me/lunnaholy)