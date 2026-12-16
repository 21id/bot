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


## Community commands

Open the link from 21ID Community Management as the Telegram group owner, then
give the bot the Telegram permissions required for the features you enable.
The bot tracks membership changes from Telegram and uses recorded memberships
for announcements. Telegram provides updates for new activity and does not
provide a full list of existing members to import.

| Command | Where to run it | Effect |
| --- | --- | --- |
| `/community_announcements on` | Community group | Keep receiving its announcements after leaving. |
| `/community_announcements off` | Community group | Stop receiving its announcements after leaving. |
| `/community_announcements off` | Private chat with the bot | Revoke former-member announcements from all communities. |
| `/manual_mention nickname` | Community group, as an administrator | Post a student's ID card. 21ID refreshes recorded cards when the student's Telegram account changes. |
| `/cancel` | Private chat with the bot | Cancel the active registration or migration flow and its verification code. |

In a community group, Telegram administrators can run `/base_create` to enable
join handling and `/list_settings` to inspect it. Use `/set_id_topic` from the
topic that should receive ID cards, `/set_join_link URL` to set the invitation
link, and `/allow_core yes` or `/allow_intensive yes` to admit that track.
Pass `no` to disallow a track. Use `/set_title text`, `/set_description text`,
and `/set_join_desc text` to update the community title, listing description,
and welcome message. Use `/disable_description` or `/disable_join_desc` to
clear those descriptions.

### Portal-managed join links

The portal queues link creation; the bot worker checks the current recorded
community owner, verifies that the linked Telegram user is the actual Telegram
group owner, and requires the bot to be an administrator with `can_invite_users`.
Links use `creates_join_request=True`; they do not bypass student verification.
Only the current community owner can read link URLs or request/update policies;
portal-wide administrator status alone does not grant this access.

Every populated campus, tribe, wave and student-ID criterion must match (any
value within a criterion is accepted). Student IDs are Mongo identity IDs, not
Telegram IDs or card numbers. Once a community has a managed link, missing,
unknown or disabled links fail closed rather than falling back to the old chat
policy. Disabling a policy denies future requests through it; it does not revoke
the Telegram URL or remove existing members.

**First-link warning:** before calling Telegram to create the first managed link,
the bot persists `chat.managed_join_links=True`. From that point, historical,
missing, unknown and disabled links are denied even if Telegram rejects creation,
times out, or policy storage fails. The marker is not automatically cleared on
failure: legacy chat policy is not restored, and an ambiguous creation is not
retried automatically. If the marker cannot be persisted, no Telegram link is
created.

Tribe restrictions require an unexpired, campus-matching
`web_school_tribe_memberships` record populated by the portal's School 21
coalition lookup. Missing or expired membership denies the restricted request.
Editable tribe artwork or manually entered member lists do not authorize access.

Use separate, collection-scoped Mongo credentials. In addition to existing bot
permissions, grant `find`, `insert`, `update` on
`web_community_join_links` and `web_community_join_requests`;
`find`, `update` on `web_community_join_link_jobs`; and `find` only on
`web_school_tribe_memberships`. The bot does not need access to
`web_peer_visibility` or `web_community_groups`. Full policy and portal
permissions: [community features](../web-app/docs/community-features.md).

This feature release is **Git-only**: no deployment, production data access,
live Telegram link creation/join requests, or live School 21 tests. Use synthetic
fixtures for review. Telegram membership updates cannot reconstruct a historical
roster; portal membership lists reflect recorded events only.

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