import os
import sys
import time

import discord

from yahoo import config


def stop(problem: str):
    """Exit code 78 tells the server not to keep restarting: a person has to fix this."""
    print(problem, file=sys.stderr)
    if os.getenv("WAIT_ON_SETUP_ERROR"):        # set in compose.yaml: Docker can't tell 78 from a crash
        print("Waiting. Fix .env, then run: docker compose up -d", file=sys.stderr, flush=True)
        while True:
            time.sleep(3600)
    sys.exit(78)


def main():
    if not config.DISCORD_TOKEN:
        stop("DISCORD_TOKEN is missing. Copy .env.example to .env and fill it in.")
    if not config.OWNER_ID:
        stop("OWNER_ID in .env is missing or isn't a number. Put your own Discord user ID there.")
    if not any(p.key for p in config.PROVIDERS):
        print("No AI key in .env yet: the bot will be online but can't chat or take commands.", file=sys.stderr)

    from yahoo.bot import Yahoo
    try:
        Yahoo().run(config.DISCORD_TOKEN, root_logger=True)
    except discord.LoginFailure:
        stop("Discord rejected the token. Reset it in the Developer Portal and update .env.")
    except discord.PrivilegedIntentsRequired:
        stop("Turn on 'Server Members Intent' and 'Message Content Intent' in the "
                 "Developer Portal > your app > Bot, then start again.")


if __name__ == "__main__":
    main()
