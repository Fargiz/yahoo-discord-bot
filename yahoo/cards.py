"""Every card looks the same: one plain box without a colour, and the buttons inside. Also the cards about Yahoo itself."""

import discord
from discord import ui

from . import config
from .emojis import brand, emoji

NAME = config.BOT_NAME
LIMIT = 4000        # Discord's cap on all the text in one message


def button(label: str, icon: str, style=discord.ButtonStyle.secondary, **more) -> ui.Button:
    return ui.Button(label=label, emoji=emoji(icon), style=style, **more)


def box(title: str = "", text: str = "", *, fields=(), sections=(), footer: str = "", footer_id: int | None = None,
        thumbnail: str = "", buttons=()) -> ui.Container:
    """`fields` are (name, value) pairs with a line each. `sections` are (heading, text) pairs with a divider above.
    `buttons` is one row, or a list of rows."""
    head = "\n".join(part for part in (f"## {title}" if title else "", text) if part)
    if fields:
        head += "\n" * bool(head) + "\n".join(f"**{name}** · {value}" for name, value in fields)
    blocks = [brand(b) for b in (head, *(f"**{heading}**\n{words}" if heading else words for heading, words in sections))]
    footer = brand(f"-# {footer}") if footer else ""
    over = sum(map(len, blocks)) + len(footer) - LIMIT
    if over > 0:        # shorten the longest part after a whole line, so no emoji or link is cut in half
        longest = max(range(len(blocks)), key=lambda n: len(blocks[n]))
        cut = blocks[longest][:-over - 2]
        blocks[longest] = (cut.rsplit("\n", 1)[0] if "\n" in cut else cut) + "\n…"
    made = ui.Container()
    for n, block in enumerate(blocks):
        if n:
            made.add_item(ui.Separator())
        shown = ui.TextDisplay(block)
        made.add_item(ui.Section(shown, accessory=ui.Thumbnail(thumbnail)) if thumbnail and not n else shown)
    if footer:
        made.add_item(ui.TextDisplay(footer, id=footer_id))
    if buttons:
        made.add_item(ui.Separator())
        for row in buttons if isinstance(buttons[0], (list, tuple)) else [buttons]:
            made.add_item(ui.ActionRow(*row))
    return made


def card(*args, **parts) -> ui.LayoutView:
    return ui.LayoutView(timeout=None).add_item(box(*args, **parts))


def small(text: str) -> ui.LayoutView:
    """A short note, such as an error only one person sees."""
    return card(text=text)


# ── About Yahoo itself, for the owner's DMs ──────────────────────────────────

def lasted(seconds: float) -> str:
    minutes = max(1, int(seconds // 60))
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    parts = [f"{n} {unit}{'s' * (n != 1)}" for n, unit in ((days, "day"), (hours, "hour"), (minutes, "minute")) if n]
    return " ".join(parts[:2])


def offline(last_seen: float) -> ui.LayoutView:
    return card(f"🔴 {NAME} is offline", "It stopped responding, so it can't chat or take commands.",
                fields=[("Last seen", f"<t:{int(last_seen)}:R>")],
                sections=[("See what happened", "```\njournalctl -u yahoo -n 50\n```"),
                          ("Start it again", "```\nsystemctl restart yahoo\n```")])


def online(seconds: float | None) -> ui.LayoutView:
    return card(f"🟢 {NAME} is back online", "Everything's running again. Nothing for you to do.",
                fields=[("Was offline for", lasted(seconds))] if seconds else [])


def ai_down(names: list[str]) -> ui.LayoutView:
    return card(f"🟠 {NAME}'s AI isn't answering",
                f"{NAME} is online, but it can't chat or take commands until an AI works again.",
                fields=[("Tried", ", ".join(names))],
                footer="Usually a used-up free limit or an outage. It often fixes itself, and I'll tell you when it does.")


def ai_back(seconds: float) -> ui.LayoutView:
    return card(f"🟢 {NAME}'s AI is working again", "Chat and commands are back.",
                fields=[("Was down for", lasted(seconds))])


def raid(server: str, joins: int, new: int) -> ui.LayoutView:
    return card("🚨 This looks like a raid", f"A lot of people are joining **{server}** at once.",
                fields=[("Joined in the last minute", joins),
                        (f"Accounts under {config.NEW_ACCOUNT_DAYS} days old", new)],
                sections=[("Stop it", f"Say this in that server:\n```\n{NAME.lower()} pause invites for an hour\n```")])
