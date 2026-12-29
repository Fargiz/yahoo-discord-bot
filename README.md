# Yahoo

[![Tests](https://github.com/Fargiz/yahoo-discord-bot/actions/workflows/tests.yml/badge.svg)](https://github.com/Fargiz/yahoo-discord-bot/actions/workflows/tests.yml) ![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

A Discord bot you talk to like a person. No slash commands.

[Website](https://yahoo-bot.netlify.app) · [Support server](https://discord.gg/rRzhp3r4vb) · [Privacy](https://yahoo-bot.netlify.app/privacy/) · [Terms](https://yahoo-bot.netlify.app/terms/)

![Example chat: Sam replies "yahoo delete that and mute him for an hour" to a scam message. Yahoo does both and lists what it did. Then Sam says "yahoo unmute alex, he got hacked" and Yahoo does it.](docs/demo.gif)

More things you can say:

- `yahoo move the VIP role above Member`
- `yahoo promote @bob`
- `yahoo lock this channel for 30 minutes and tell everyone to chill`
- `yahoo undo that`
- `yahoo remember movie night is Friday at 9`, and then anyone can ask when it is

## Make your own bot

You need Python 3.10 or newer, a Discord account and at least one AI key.

**1. Create the bot on Discord**

- Open the [Developer Portal](https://discord.com/developers/applications), press **New Application** and name it.
- Under **Bot**, turn on **Server Members Intent** and **Message Content Intent**. Press **Reset Token** and copy the token.
- Under **OAuth2 > URL Generator**, tick `bot`, then the permissions for what it should do. It can't do more than you tick.
  - To talk: View Channels, Send Messages, Send Messages in Threads, Add Reactions, Read Message History
  - For people: Moderate Members, Kick Members, Ban Members, Manage Nicknames, Move Members
  - For messages: Manage Messages, Pin Messages, Create Polls, Mention Everyone
  - For the server: Manage Roles, Manage Channels, Manage Server, View Audit Log
  - For tickets: Create Private Threads, and Manage Threads so that closed ones are locked
  - To lock threads and voice channels too: Create Public Threads, Create Private Threads, Connect
- Open the link it makes to invite the bot to your server.

**2. Get an AI key**

| Provider | Get a key | Used for |
|---|---|---|
| Gemini | [aistudio.google.com](https://aistudio.google.com/apikey) | chat and commands, sees images |
| Groq | [console.groq.com](https://console.groq.com/keys) | chat and commands |
| OpenRouter | [openrouter.ai](https://openrouter.ai/keys) | chat only |

They're asked in that order. When one is slow or hits its limit, the next one steps in, so add at least two if you can.

**3. Set it up**

```
git clone https://github.com/Fargiz/yahoo-discord-bot.git
cd yahoo-discord-bot
```

Copy `.env.example` to `.env` and fill it in. `BOT_NAME` is what people call your bot.
Never share or upload `.env`: anyone with your token controls your bot.

**4. Start it**

- With [Docker](https://docs.docker.com/get-started/get-docker/), on any system: `docker compose up -d`.
  It starts again by itself after a crash or reboot, and its memory is kept in a Docker volume.
  `docker compose logs -f` shows what it's doing. After an update, run `docker compose up -d --build`.
- Windows: double-click `start.bat`. The first start installs what it needs.
- Linux or Mac:

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

**5. Move its role up.** In **Server Settings > Roles**, drag the bot's role above every role it should manage.

Its emojis need nothing from you: it uploads them to your bot on the first start. To draw your own, change
`make_emojis.py` and run it (needs `pip install pillow`).

![Yahoo's emojis](docs/emojis.png)

## Running it 24/7 on a Linux server

For Debian or Ubuntu with systemd. It gets its own user, starts with the server and restarts after a crash.
From Windows, with SSH key login as root:

```
powershell -ExecutionPolicy Bypass -File ops\deploy.ps1 root@your-server
ssh -t root@your-server python3 /opt/yahoo/ops/set_keys.py
```

The first line installs or updates it and the second asks for your keys. The code lives in `/opt/yahoo` and
its memory in `/var/lib/yahoo`. To see what it's doing: `journalctl -u yahoo -n 50`

It looks after itself there:

- A copy of its memory is saved every day in `/var/lib/yahoo/backups`, and the last 7 are kept. They're on the
  same server, so also keep one elsewhere: `ops\fetch_backup.ps1 -Daily` copies the newest to your Windows PC every day.
- You get a DM if it goes offline for 5 minutes or every AI keeps failing, and another when it's back.
  If the whole server goes down, no DM can be sent.

Each server gets 15 chat replies a minute and 300 a day, so one busy server can't use up your free AI limit.
People who command the bot aren't limited. Change the numbers in `yahoo/config.py`.

Don't run the same bot token in two places, or every command happens twice.

## First things to tell it

- `yahoo setup` opens a card with menus: the log channel, who else can command it, the welcome channel and automatic
  moderation, which is off until you turn it on. It also shows what's in its way, like roles above its own
- `yahoo help` shows everything it can do
- `yahoo set the ranks to Member, Helper, Mod` (lowest first), so promote and demote work
- `yahoo our timezone is London time`, so "Friday at 8" means your Friday at 8
- `yahoo give everyone who joins the Member role`
- `yahoo make a card to pick Gamer, Artist or Music`: people press a button to get the role
- `yahoo set up tickets in #support`: a button opens a private thread with the staff
- `yahoo also log deleted messages and who joins`, once you have a private log channel
- `yahoo ignore #partners for automod`, and `yahoo mute people for a day at 5 warnings`

## What it can do

| Area | Actions |
|---|---|
| People | mute, unmute, kick, ban, unban, warn, nickname, DM, move or disconnect in voice, look up who joined lately |
| Messages | delete one, delete many (by person or text), pin, unpin, post, ping everyone |
| Channels | lock, unlock, slowmode, rename, topic, create, delete, make private ("only for staff", "only for me and bob") or public |
| Roles | give, take, promote, demote, move up/down, create, edit, delete |
| Community | welcome messages, roles for new members, cards to pick your own roles, tickets, reminders and scheduled or repeating messages, polls, giveaways, "what did I miss?" |
| Memory | remember things about your server, so anyone can ask about them, and forget them again |
| By itself, if you turn it on | delete spam, scam links and invites, mute repeat offenders, warn you about raids, mute after too many warnings |
| Itself | setup card, trusted roles, log channel, fuller log (deleted and edited messages, joins, leaves), always-on channels, forget a chat |

**Reports:** anyone can reply `yahoo report this` to a bad message. It lands in the log channel with buttons to delete it,
mute whoever wrote it, or ignore it. The request is removed from the chat, so nobody there sees who reported it.

**Tickets:** the button opens a private thread that only that member and the staff can see. "Staff" is everyone with a role
you trusted (`yahoo setup`), and admins. Closing it locks the thread (with the "Manage Threads" permission),
and it can still be read.

**Fuller log:** off until you turn it on. It leaves out private channels, and it stops if ordinary members can see the log
channel. Yahoo only knows messages it saw since it last started.

**Your data:** anyone can say `yahoo delete my data` to have their chats, own reminders and giveaway entries deleted.

**Time limits:** bans, locks, slowmode and given roles can end by themselves ("give her VIP for a week").
They survive a restart. If Yahoo was off when one ended, it catches up on the next start.

**Undo:** "undo that" reverses your previous command: mutes, bans, unmutes, roles, ranks, nicknames, locks,
slowmode, pins, renames, created channels or roles, cleared warnings and Yahoo's settings. Kicks, sent messages and
deleted things can't come back.

## How it stays safe

- Only you, and roles you trust, can give commands. Everyone else can only chat.
- You can't use Yahoo to do something your own Discord permissions and role don't allow. That goes for the buttons under a
  report too.
- Kicks, bans, pings, deleting channels or roles, giving powerful roles and deleting more than 25
  messages wait until the person who asked confirms it with a button, or by typing "yes".
- After reading a chat to sum it up, Yahoo can't change anything until your next message, so nothing written there
  can trick it.
- Lines starting with ✓ are written by the code after an action worked, not by the AI.
- What people write to Yahoo, and recent messages around commands, are sent to the AI provider you set up.
  Google may use free-tier Gemini chats to improve its products.

## Changing things

- Name, keys, and the support, privacy and terms links under `yahoo help`: `.env`
- Personality, status, limits and AI providers: `yahoo/config.py`
- A new action: add a function to `yahoo/actions.py`, and its name to `yahoo/help.py`
- Tests: `pip install -r requirements.txt pytest pytest-asyncio`, then `python -m pytest`.
  GitHub also runs them on every change, on Linux and Windows, and checks that the Docker setup works

## License

[MIT](LICENSE). Use it, change it, make it yours. This is a hobby project and isn't connected to Yahoo Inc.
