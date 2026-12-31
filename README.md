![GIF of 21ID logo with 360 Spinning animation](./misc/images/21id.gif)

# 21ID Telegram Bot

[21ID Telegram bot](https://t.me/id_21bot) is 21ID interface in Telegram, to 
register and verify students, allowing community admins to add verified students to 
their chats and students to search and contact each other (via in-bot notification 
system)

Documentation: [community commands and join links](./docs/communities.md), 
[webhook and mass forward](./docs/webhook.md), [development](./AGENTS.md)

## Run

Needs Python 3.14, [uv](https://docs.astral.sh/uv/) and Podman or Docker.

```sh
uv sync --locked && source .venv/bin/activate
cp materials/.env.sample dev.env   # fill it in; never commit it
scripts/dev.sh                     # starts the services, then the bot
```

Telegram delivers updates by webhook, so the bot also needs a public HTTPS address: see 
[webhook](./docs/webhook.md).


### About 21ID
21ID is an identification system, developed by Tashkent and Samarkand campus 
students - to make process of finding other peers and joining School 21 communities 
easier


## Sign-in from the web

The portal opens `t.me/<bot>?start=si_<request>_<token>`. The bot shows where the sign-in was asked for and from which device, and asks to press the number that page shows; a wrong number or "It wasn't me" refuses the request. The bot warns not to continue with a link somebody else sent. For everyone, linked or not, it then passes on the nickname it knows, or asks for it, and the browser proves it by school email. The bot creates and links nothing here. The message gives the device, IP address and approximate place, and keeps a "This was not me" button. After one confirmation it ends the request. From the student's connected Telegram it also signs the account out everywhere, has the portal take back what was added since, and reports when that is done; from any other it ends only the session the request opened. A second account opening the same link stops the request. One request takes one Telegram account, and one account may open 10 in ten minutes.

## Contributing
We'd love for you to create **pull requests from the development branch (develop)**. 
Latest releases are created from the _main branch_.

You can find our plans for the future releases, needed fixes, mentioned bugs and 
other things in the repository
[community discussions](https://github.com/21id/community/discussions)


## Contact us
- [21ID Telegram Channel](https://t.me/ident21)
- [21ID GitHub Organization](https://github.com/21id)
- [Emil aka. lunnaholy (kristana)](https://t.me/lunnaholy)
- [Aleksey aka. megaplov aka. (daemonpr)](https://t.me/megaplov)
