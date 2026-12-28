"""Runs every 2 minutes on the server, apart from the bot. DMs the owner when the bot has shown
no sign of life for a while, and again when it's back."""

import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yahoo import cards, config  # noqa: E402

DOWN_AFTER = 300
DATA = config.DB_PATH.parent
TOLD = DATA / "down_alert"


def discord_post(path, body):
    req = urllib.request.Request("https://discord.com/api/v10" + path, json.dumps(body).encode(), {
        "Authorization": f"Bot {config.DISCORD_TOKEN}", "Content-Type": "application/json",
        "User-Agent": "DiscordBot (https://discord.com, 1.0)"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def tell_owner(card):
    dm = discord_post("/users/@me/channels", {"recipient_id": str(config.OWNER_ID)})
    discord_post(f"/channels/{dm['id']}/messages", {"embeds": [card]})


def check(now):
    try:
        seen = (DATA / "heartbeat").stat().st_mtime
    except FileNotFoundError:
        return "never started"
    quiet = now - seen
    if quiet > DOWN_AFTER and not TOLD.exists():
        tell_owner(cards.offline(seen))
        TOLD.write_text(str(seen))
        return "told the owner it's down"
    if quiet <= DOWN_AFTER and TOLD.exists():
        since = TOLD.read_text()
        tell_owner(cards.online(now - float(since) if since else None))
        TOLD.unlink()
        return "told the owner it's back"
    return "nothing new"


if __name__ == "__main__":
    print(check(time.time()))
