"""Yahoo's own emojis, drawn by make_emojis.py. The code uses normal ones, and they turn into these on a card.

Discord ties them to one bot. So each bot uploads its own set when it starts, and until then the normal ones show."""

import json
import logging
import re
from pathlib import Path

import discord

from . import config

log = logging.getLogger("yahoo.emojis")

ART = Path(__file__).parent / "emoji_art"
SAVED = config.DB_PATH.parent / "emoji_ids.json"        # for ops/watch.py, which runs without the bot
SWAP: dict[str, str] = json.loads((ART / "emoji_swap.json").read_text(encoding="utf-8"))
OURS = re.compile(rf"<:(?:{'|'.join(SWAP.values())}):\d+> ?")
# Only at the start of a line, where the code puts them. The rest may be someone's own words
AT_START = re.compile(rf"(?m)^((?:#+ |-# |- |\*\*)*)({'|'.join(map(re.escape, SWAP))})")

try:
    IDS: dict[str, int] = json.loads(SAVED.read_text(encoding="utf-8"))
except (OSError, ValueError):
    IDS = {}


def brand(said: str) -> str:
    def own(found):
        name = SWAP[found[2]]
        return f"{found[1]}<:{name}:{IDS[name]}>" if name in IDS else found[0]
    return AT_START.sub(own, said)


def emoji(normal: str) -> discord.PartialEmoji | str:
    """For buttons and reactions."""
    name = SWAP[normal]
    return discord.PartialEmoji(name=name, id=IDS[name]) if name in IDS else normal


async def upload(client: discord.Client):
    try:
        there = {e.name: e.id for e in await client.fetch_application_emojis()}
        IDS.clear()
        for file in sorted(ART.glob("*.png")):
            if file.stem not in there:
                made = await client.create_application_emoji(name=file.stem, image=file.read_bytes())
                there[file.stem] = made.id
            IDS[file.stem] = there[file.stem]
        SAVED.write_text(json.dumps(IDS), encoding="utf-8")
    except Exception:       # the normal ones do the job too
        log.exception("couldn't get my emojis ready")
