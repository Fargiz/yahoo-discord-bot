"""What the staff has Yahoo remember about a server. Anyone can ask about it."""

import datetime
import re

from . import config
from .extras import known_zone
from .toolkit import Context, ToolError, number, safe, text, tool, zone_of

DAYS = {"yesterday": -1, "today": 0, "tonight": 0, "tomorrow": 1}
DAY_WORD = re.compile(rf"\b({'|'.join(DAYS)})\b", re.IGNORECASE)


def facts(store, guild_id: int) -> list[dict]:
    return store.get(guild_id, "facts", [])


def with_dates(fact: str, now: datetime.datetime) -> str:
    """"Tomorrow" is wrong a day later. The AIs don't reliably write the date instead."""
    def date(found):
        word = found[0].lower()
        day = f"{now + datetime.timedelta(days=DAYS[word]):%A %Y-%m-%d}"
        return f"the night of {day}" if word == "tonight" else day
    return DAY_WORD.sub(date, fact)


@tool("Remember (save, note, keep in mind) something about this server, so that anyone can ask about it later.",
      {"fact": text("What to remember, in their own words. Leave days and times the way they said them")},
      required=["fact"])
async def remember_fact(ctx: Context, fact):
    known, fact = facts(ctx.store, ctx.guild.id), " ".join(fact.split())
    if DAY_WORD.search(fact):
        fact = with_dates(fact, datetime.datetime.now(known_zone(ctx)))
    if len(fact) > config.FACT_CHARS:
        raise ToolError(f"that's too long, {config.FACT_CHARS} characters is the most I can remember in one go")
    if len(known) >= config.MAX_FACTS:
        raise ToolError(f"I already remember {len(known)} things, and that's the most. They can have me forget some first")
    if fact.lower() in (f["text"].lower() for f in known):
        raise ToolError("I already remember that")
    n = max((f["number"] for f in known), default=0) + 1
    day = datetime.datetime.now(zone_of(ctx.store, ctx.guild.id) or datetime.timezone.utc)
    ctx.store.set(ctx.guild.id, "facts", [*known, {"number": n, "text": fact, "day": f"{day:%A %Y-%m-%d}"}])
    ctx.undo = ("forget_fact", {"number": n})
    return f"remembered: {safe(fact)}"


@tool("Forget something that was remembered about this server.",
      {"number": number("Its number in the CONTEXT")}, required=["number"])
async def forget_fact(ctx: Context, number):
    known = facts(ctx.store, ctx.guild.id)
    gone = next((f for f in known if f["number"] == number), None)
    if not gone:
        raise ToolError(f"I don't remember anything with number {number}")
    ctx.store.set(ctx.guild.id, "facts", [f for f in known if f != gone])
    ctx.undo = ("remember_fact", {"fact": gone["text"]})
    return f"forgot: {safe(gone['text'])}"


def for_the_ai(store, guild_id: int) -> str:
    known = facts(store, guild_id)
    if not known:
        return ""
    return "\n".join(["What the staff had you remember about this server:",
                      *(f"{f['number']}. {f['text']} (saved {f['day']})" for f in known)])
