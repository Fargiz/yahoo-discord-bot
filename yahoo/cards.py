"""The cards the owner gets by DM. Plain dicts, so ops/watch.py can send them without the bot running."""

from datetime import datetime, timezone

from . import config

RED, AMBER, GREEN, PURPLE, GREY = 0xF0476B, 0xF5A524, 0x35C98B, 0x9B6CFF, 0x80848E
NAME = config.BOT_NAME


def card(color: int, title: str, text: str, *fields: tuple[str, str, bool]) -> dict:
    return {"color": color, "title": title, "description": text,
            "fields": [{"name": name, "value": value, "inline": inline} for name, value, inline in fields],
            "footer": {"text": f"{NAME} status"}, "timestamp": datetime.now(timezone.utc).isoformat()}


def lasted(seconds: float) -> str:
    minutes = max(1, int(seconds // 60))
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    parts = [f"{n} {unit}{'s' * (n != 1)}" for n, unit in ((days, "day"), (hours, "hour"), (minutes, "minute")) if n]
    return " ".join(parts[:2])


def offline(last_seen: float) -> dict:
    return card(RED, f"🔴 {NAME} is offline", "It stopped responding, so it can't chat or take commands.",
                ("Last seen", f"<t:{int(last_seen)}:R>", False),
                ("See what happened", "```\njournalctl -u yahoo -n 50\n```", False),
                ("Start it again", "```\nsystemctl restart yahoo\n```", False))


def online(seconds: float | None) -> dict:
    return card(GREEN, f"🟢 {NAME} is back online", "Everything's running again. Nothing for you to do.",
                *([("Was offline for", lasted(seconds), False)] if seconds else []))


def ai_down(names: list[str]) -> dict:
    return card(AMBER, f"🟠 {NAME}'s AI isn't answering",
                f"{NAME} is online, but it can't chat or take commands until an AI works again.",
                ("Tried", "\n".join(f"• {n}" for n in names), False),
                ("Usual reasons", "A used-up free limit, or an outage. It often fixes itself, and I'll tell you when it does.",
                 False))


def ai_back(seconds: float) -> dict:
    return card(GREEN, f"🟢 {NAME}'s AI is working again", "Chat and commands are back.",
                ("Was down for", lasted(seconds), False))


def raid(server: str, joins: int, new: int) -> dict:
    return card(RED, "🚨 This looks like a raid", f"A lot of people are joining **{server}** at once.",
                ("Joined in the last minute", str(joins), True),
                (f"Accounts under {config.NEW_ACCOUNT_DAYS} days old", str(new), True),
                ("Stop it", f"Say this in that server:\n```\n{NAME.lower()} pause invites for an hour\n```", False))
