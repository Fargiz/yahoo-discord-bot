""""yahoo delete my data": anyone can have what Yahoo saved about them deleted. No AI."""

import re

import discord

from . import cards, config
from .help import plain
from .toolkit import ask, counted

ASKED = re.compile(r"((can|could|would) (you|u) )?(i want (you|u) to )?"
                   r"((delete|erase|remove|clear|wipe) (all )?(of )?my (personal )?(data|info|information)( now)?"
                   r"|(delete|erase|remove|forget) (everything|all|what) (you|u) (know|have|saved|stored)( saved)? (about|on) me"
                   r"|forget (everything |all )?about me|forget me)")
QUESTION = """delete what I saved about you? That's:
- our chats, in every server and in DMs
- reminders you set for yourself
- the giveaways you joined, so you're out of any that are still running

It can't be undone."""


def is_asked(said: str) -> bool:
    """Only the whole request: "delete my messages" is an order for the AI."""
    return bool(ASKED.fullmatch(plain(said)))


async def handle(client, message: discord.Message):
    if not (await ask(client, message, QUESTION)).answer:
        return
    gone = client.store.erase(message.author.id)
    await message.reply(view=cards.card(
        "✅ Deleted", fields=[("Chat messages", gone["chats"]), ("Reminders", gone["reminders"]),
                              ("Giveaway entries", gone["entries"])],
        sections=[("What stays", "Warnings, and the list of what staff had me do. Those belong to the server, so ask its "
                                 "staff.")],
        footer=f"Backups still hold a copy for up to {counted(config.BACKUPS_KEPT, 'day')}"))
