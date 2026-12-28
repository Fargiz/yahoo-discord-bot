# Yahoo

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

A Discord bot you talk to like a person. No slash commands.

> hey yahoo delete that and mute him for an hour
> yahoo move the VIP role above Member
> yahoo promote @bob
> yahoo lock this channel for 30 minutes and tell everyone to chill
> yahoo undo that

## Make your own bot

You need Python 3.10 or newer, a Discord account and at least one AI key.

**1. Create the bot on Discord**

- Open the [Developer Portal](https://discord.com/developers/applications), press **New Application** and name it.
- Under **Bot**, turn on **Server Members Intent** and **Message Content Intent**. Press **Reset Token** and copy the token.
- Under **OAuth2 > URL Generator**, tick `bot`, then the permissions for what it should do: View Channels,
  Send Messages, Read Message History, Manage Messages, Moderate Members, Manage Roles, Manage Channels,
  Kick Members, Ban Members. Open the link it makes to invite the bot to your server.

**2. Get an AI key**

| Provider | Get a key | Used for |
|---|---|---|
| Gemini | [aistudio.google.com](https://aistudio.google.com/apikey) | chat and commands, sees images |
| Groq | [console.groq.com](https://console.groq.com/keys) | chat and commands |
| Cerebras | [cloud.cerebras.ai](https://cloud.cerebras.ai) | chat and commands |
| Claude | [platform.claude.com](https://platform.claude.com) | chat and commands, sees images |
| OpenRouter | [openrouter.ai](https://openrouter.ai/keys) | chat only |

They're tried in that order. Add two if you can, so one covers for the other when it hits a limit.

**3. Set it up**

```
git clone https://github.com/Fargiz/yahoo-discord-bot.git
cd yahoo-discord-bot
```

Copy `.env.example` to `.env` and fill it in. `BOT_NAME` is what people call your bot.
Never share or upload `.env`: anyone with your token controls your bot.

**4. Start it**

- Windows: double-click `start.bat`. The first start installs what it needs.
- Linux or Mac:

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

**5. Move its role up.** In **Server Settings > Roles**, drag the bot's role above every role it should manage.

## Running it 24/7 on a Linux server

For Debian or Ubuntu with systemd. It gets its own user, starts with the server and restarts after a crash.
From Windows, with SSH key login as root:

```
powershell -ExecutionPolicy Bypass -File ops\deploy.ps1 root@your-server
ssh -t root@your-server python3 /opt/yahoo/ops/set_keys.py
```

The first line installs or updates it and the second asks for your keys. The code lives in `/opt/yahoo` and
its memory in `/var/lib/yahoo`. To see what it's doing: `journalctl -u yahoo -n 50`

Don't run the same bot token in two places, or every command happens twice.

## First things to tell it

- `yahoo set the ranks to Member, Helper, Mod` (lowest first), so promote and demote work
- `yahoo log everything in #mod-log`
- `yahoo take commands from the Mod role`, if you want your mods to use it too

## What it can do

| Area | Actions |
|---|---|
| People | mute, unmute, kick, ban, unban, warn, nickname, DM, move or disconnect in voice |
| Messages | delete one, delete many (by person or text), pin, unpin, post, ping everyone |
| Channels | lock, unlock, slowmode, rename, topic, create, delete |
| Roles | give, take, promote, demote, move up/down, create, edit, delete |
| Itself | settings, trusted roles, log channel, always-on channels, forget a chat |

**Time limits:** bans, locks, slowmode and given roles can end by themselves ("give her VIP for a week").
They survive a restart. If Yahoo was off when one ended, it catches up on the next start.

**Undo:** "undo that" reverses your previous command: mutes, bans, unmutes, roles, ranks, nicknames, locks,
slowmode, pins, renames and created channels or roles. Kicks, sent messages and deleted things can't come back.

## How it stays safe

- Only you, and roles you trust, can give commands. Everyone else can only chat.
- You can't use Yahoo to do something your own Discord permissions and role don't allow.
- Kicks, bans, pings, deleting channels or roles, giving powerful roles and deleting more than 25
  messages wait for a button press from the person who asked.
- Lines starting with ✓ are written by the code after an action worked, not by the AI.
- What people write to Yahoo, and recent messages around commands, are sent to the AI provider you set up.
  Google may use free-tier Gemini chats to improve its products.

## Changing things

- Name and keys: `.env`
- Personality, limits and AI providers: `yahoo/config.py`
- A new action: add a function to `yahoo/actions.py`
- Tests: `pip install -r requirements.txt pytest pytest-asyncio`, then `python -m pytest`

## License

[MIT](LICENSE). Use it, change it, make it yours. This is a hobby project and isn't connected to Yahoo Inc.
