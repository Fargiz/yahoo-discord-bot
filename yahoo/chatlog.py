"""The fuller log: deleted and edited messages, and who comes and goes. Off until someone turns it on. No AI.

Nothing here is saved by Yahoo. It only knows the messages it saw since it started."""

import asyncio
import logging
from collections import defaultdict

import discord

from . import cards, config
from .actions import check_runs_server
from .setup_card import is_public
from .toolkit import TROUBLE, Context, ToolError, flag, safe, tool, words_in

log = logging.getLogger("yahoo.chatlog")

SHOWN_CHARS, SHOWN_LINES = 500, 6   # of each message
AT_ONCE = 8                         # entries on one card


def quote(said: str) -> str:
    lines = [line for line in safe(said[:SHOWN_CHARS]).splitlines() if line.strip()] or ["nothing I can show"]
    if len(lines) > SHOWN_LINES or len(said) > SHOWN_CHARS:
        lines[SHOWN_LINES - 1:] = [*lines[SHOWN_LINES - 1:SHOWN_LINES], "..."]
    return "\n".join(f"> {line}" for line in lines)


def who(person) -> str:
    return f"{person.mention} ({safe(person.name)})"


class ChatLog:
    def __init__(self, bot):
        self.bot = bot
        self.waiting: dict[int, list[str]] = defaultdict(list)      # server → entries for the next card
        self.tasks: set[asyncio.Task] = set()
        self.quiet: set[int] = set()        # messages Yahoo deletes to keep something private

    def channel_for(self, guild: discord.Guild | None):
        """Where to write, or None if it's off. Ordinary members must not read there what the staff deleted."""
        store = self.bot.store
        if not guild or not store.get(guild.id, "chat_log"):
            return None
        channel = guild.get_channel(store.get(guild.id, "log_channel") or 0)
        return channel if channel and not is_public(channel) else None

    def add(self, guild: discord.Guild, entry: str):
        self.waiting[guild.id].append(entry)
        if len(self.waiting[guild.id]) == 1:        # a few seconds' worth goes on one card
            task = asyncio.create_task(self.write(guild))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def write(self, guild: discord.Guild):
        await asyncio.sleep(config.CHAT_LOG_SECONDS)
        entries, channel = self.waiting.pop(guild.id, []), self.channel_for(guild)
        if not channel:
            return
        shown, more = entries[:AT_ONCE], len(entries) - AT_ONCE
        try:
            await channel.send(view=cards.card(text="\n".join(shown), footer=f"And {more} more" if more > 0 else ""))
        except TROUBLE as e:
            log.warning("couldn't write to the log channel: %r", e)

    def of_interest(self, message: discord.Message | None) -> bool:
        """Messages from private channels stay out: not everyone who reads the log may read those."""
        if not message or message.author.bot or not self.channel_for(message.guild):
            return False
        channel = message.channel
        if isinstance(channel, discord.Thread):
            if channel.is_private() or not channel.parent:
                return False
            channel = channel.parent
        return isinstance(channel, discord.abc.GuildChannel) and is_public(channel)

    def deleted(self, message: discord.Message | None):
        if message and message.id in self.quiet:
            self.quiet.discard(message.id)
        elif self.of_interest(message):
            self.add(message.guild, f"🗑️ **Deleted** · {who(message.author)} in {message.channel.mention}\n"
                                    f"{quote(words_in(message))}")

    def edited(self, before: discord.Message | None, after: discord.Message):
        if before and before.content != after.content and self.of_interest(after):
            self.add(after.guild, f"✏️ **Edited** · {who(after.author)} in {after.jump_url}\n"
                                  f"{quote(before.clean_content)}\n**Now**\n{quote(after.clean_content)}")

    def joined(self, member: discord.Member):
        if self.channel_for(member.guild):
            self.add(member.guild, f"👋 **Joined** · {who(member)}, account made <t:{int(member.created_at.timestamp())}:R>")

    def left(self, member: discord.Member):
        if member.id != self.bot.user.id and self.channel_for(member.guild):
            self.add(member.guild, f"🚪 **Gone** · {who(member)} left or was removed")


@tool("Also log deleted and edited messages, and who joins or leaves, in the log channel. Or stop that.",
      {"on": flag("True or false")}, required=["on"], perms=["view_audit_log"], owner_only=True)
async def set_chat_log(ctx: Context, on):
    check_runs_server(ctx)
    channel = ctx.guild.get_channel(ctx.store.get(ctx.guild.id, "log_channel") or 0)
    if on and not channel:
        raise ToolError("there's no log channel yet. They have to choose one first, with set_log_channel")
    if on and is_public(channel):
        raise ToolError(f"ordinary members can see {channel.name}, and they'd read there what was deleted. "
                        "It has to be made private first")
    if bool(ctx.store.get(ctx.guild.id, "chat_log")) == on:
        raise ToolError(f"that's already {'on' if on else 'off'}")
    ctx.store.set(ctx.guild.id, "chat_log", on)
    ctx.undo = ("set_chat_log", {"on": not on})
    return (f"logging deleted and edited messages, joins and leaves in {channel.mention}" if on
            else "stopped logging deleted and edited messages, joins and leaves")
