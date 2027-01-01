# Communities

A community is a Telegram group connected to 21ID. The group owner opens the link from
Community Management in the portal, then gives the bot the Telegram permissions needed
for the features they enable. Telegram reports new membership changes only; it never
gives bots the list of existing members, so earlier members are not imported.

## Commands

| Command | Where | Effect |
| --- | --- | --- |
| `/community_announcements on` or `off` | Group | Keep or stop receiving its announcements after leaving |
| `/community_announcements off` | Private chat | Stop announcements from all communities the student left |
| `/cancel` | Private chat | Cancel registration or migration and its code |

For group administrators:

| Command | Effect |
| --- | --- |
| `/base_create` | Turn on join handling |
| `/list_settings` | Show the settings |
| `/manual_mention nickname` | Post a student's ID card |
| `/set_id_topic` | Send ID cards to the topic where it is run |
| `/set_join_link URL` | Set the Telegram link ([rules](#visibility-and-the-telegram-link)) |
| `/allow_core yes` or `no`, `/allow_intensive yes` or `no` | Admit or refuse a track |
| `/set_title`, `/set_description`, `/set_join_desc` | Set the title, listing description and welcome message |
| `/disable_description`, `/disable_join_desc` | Clear them |

## Visibility and the Telegram link

A community is `public` or `private`; one without `visibility` is private. The owner or a
portal operator changes it in the portal.

The bot's **Communities** list shows the public communities to everyone. A verified
student also sees the private ones (🔒) they are a member of, own or manage. The bot
administrator sees all of them. A community's card carries its Telegram link for everyone
when public, and only for members, the owner and managers when private.

`/set_join_link` accepts `https://t.me/<username>` or an invite
(`https://t.me/+<INVITE>` or `https://t.me/joinchat/<INVITE>`). A public community
accepts only the username form, so that an invite is not published by mistake. Anyone
who gets an invite can join; a portal join link checks each student.

## Join links managed in the portal

The portal queues link creation. Before creating a link the bot checks that the
requester is the recorded community owner and the real Telegram group owner, and that
the bot may invite users. Links only create join requests, so students are still
verified. Only the community owner can see or change them.

A policy can limit campus, tribe, wave and student ID (the Mongo identity ID). Every
filled criterion must match; any value inside one is enough. Tribe checks need an
unexpired `web_school_tribe_memberships` record from the portal's School 21 lookup.
Disabling a policy refuses new requests; it does not revoke the Telegram URL or remove
members.

**The first managed link cannot be undone.** The bot stores
`chat.managed_join_links=True` before it calls Telegram. From then on requests through
unknown, missing or disabled links are refused, even if Telegram rejected the creation,
and the old chat policy does not come back. Uncertain creations are not retried.

### Mongo permissions

On top of the bot's own collections:

| Actions | Collections |
| --- | --- |
| `find`, `insert`, `update` | `web_community_join_links`, `web_community_join_requests` |
| `find`, `update` | `web_community_join_link_jobs` |
| `find` | `web_school_tribe_memberships` |
