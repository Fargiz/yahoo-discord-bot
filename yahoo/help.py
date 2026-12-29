""""yahoo help": a card with everything the bot can do. Written by hand, so it needs no AI."""

import re

import discord
from discord import ui

from . import cards, config
from .emojis import emoji
from .toolkit import is_mod

NAME = config.BOT_NAME
CALL = config.TRIGGER_WORD

# Heading, what it covers, things to say, the tools behind it, only for the bot's owner
SECTIONS = [
    ("👤 People", "mute, unmute, kick, ban, unban, warn, nickname, DM, voice, member info",
     ["mute bob for 10 min", "warn bob for spamming", "ban bob for a week"],
     "mute_member unmute_member kick_member ban_member unban_user warn_member clear_warnings set_nickname "
     "move_in_voice dm_member find_members member_info", False),
    ("💬 Messages", "delete, pin, unpin, post, report to the staff",
     ["delete that (as a reply)", "delete the last 20 messages from bob", "post hello in #general",
      "report this (as a reply, everyone can do that)"],
     "delete_message delete_messages pin_message send_message", False),
    ("📁 Channels", "lock, unlock, slowmode, rename, topic, create, delete, private or public",
     ["lock this channel for 30 min", "set slowmode to 10 seconds", "make a private channel called mod-log"],
     "lock_channel unlock_channel set_slowmode edit_channel create_channel delete_channel", False),
    ("🎭 Roles", "give, take, promote, demote, move up or down, create, edit, delete",
     ["give bob the VIP role for a week", "promote bob", "move the VIP role above Member"],
     "give_role take_role promote_member move_role create_role edit_role delete_role", False),
    ("🎉 Community", "polls, giveaways, reminders, scheduled messages, welcomes, role buttons, tickets",
     ["make a poll: movie night, Dune or Up?", "do a Nitro giveaway for 2 days",
      "remind me in 20 min to check the oven", "what's scheduled?", "cancel number 2",
      "welcome new people in #general", "give everyone who joins the Member role",
      "make a card to pick Gamer, Artist or Music", "set up tickets in #support"],
     "create_poll start_giveaway end_giveaway reroll_giveaway schedule_message list_scheduled cancel_scheduled "
     "set_welcome set_auto_role post_role_card set_tickets", False),
    ("🧠 Memory", "things about this server that anyone can ask me",
     ["remember movie night is Friday at 9", "when's movie night?", "forget the movie night thing"],
     "remember_fact forget_fact", False),
    ("👀 Catch up", "summaries, server info, who joined, what I did lately",
     ["what did I miss?", "sum up #general from the last 5 hours", "who joined today?", "what did you do lately?"],
     "read_chat server_info recent_actions", False),
    ("🛡️ Protection", "spam, scam links, invites, raids, automatic mutes for warnings",
     ["turn on automod", "ignore #partners for automod", "mute people for a day at 5 warnings"],
     "set_automod ignore_channel set_warning_step", True),
    ("⚙️ Setup", "who I listen to, ranks, log channel, channels where I always reply",
     ["setup (a card with menus, and what's in my way)", "take commands from the Mod role",
      "set the ranks to Member, Helper, Mod", "log everything in #mod-log",
      "also log deleted messages and who joins", "reply to everything in #bot-chat"],
     "trust_role set_rank_ladder set_log_channel set_chat_log set_always_on", True),
    ("↩️ Good to know", "undo, settings, pausing invites, timezone, forgetting a chat, your data",
     ["undo that", "show your settings", "pause invites for an hour", "our timezone is London time", "forget this chat",
      "delete my data (what I saved about you, everyone can do that)"],
     "undo_last show_settings pause_invites set_timezone forget_chat", False),
]

ASKED = re.compile(
    r"(show |list |give me |see )?(me )?((all|your|the) )*(help|commands?)( (menu|list|command|card|page))?"
    r"|what (can|do) (you|u) do|what are (you|your|ur) (commands|able to do)"
    r"|(show|list|tell)( me)? (everything|all( the)? things|what) (you|u) can do", re.IGNORECASE)


def plain(said: str) -> str:
    """What they want, without the greeting, the bot's name and punctuation."""
    said = re.sub(rf"(?<!\w)(hey|hi|yo|ok|pls|please|{re.escape(CALL)})(?!\w)|[^\w' ]", " ", said.lower())
    return " ".join(said.split())


def is_question(said: str) -> bool:
    """Only plain requests for the list: "help me with my homework" is for the AI."""
    words = plain(said)
    return bool(ASKED.fullmatch(words)) and words != "me help"


def to_copy(example: str) -> str:
    """In a box of its own, because Discord puts a copy button on those. A note in brackets goes above it."""
    said, _, note = example.partition(" (")
    return (f"-# {note.rstrip(')')}\n" if note else "") + f"```\n{CALL} {said}\n```"


class HelpMenu(ui.DynamicItem[ui.Select], template=r"help:(?P<by>\d+)"):
    """Picks what the card shows. All it needs is in its ID, so it still works after a restart."""

    def __init__(self, by: int, owner: bool = False, shown: int | None = None):
        options = [discord.SelectOption(label="Overview", value="all", emoji=emoji("🔮"), default=shown is None)]
        for n, (heading, covers, _, _, owner_only) in enumerate(SECTIONS):
            if owner or not owner_only:
                icon, _, label = heading.partition(" ")
                options.append(discord.SelectOption(label=label, value=str(n), emoji=emoji(icon), description=covers[:100],
                                                    default=n == shown))
        super().__init__(ui.Select(custom_id=f"help:{by}", options=options))
        self.by = by

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["by"]))

    async def callback(self, interaction):
        if interaction.user.id != self.by:
            await interaction.response.send_message(view=cards.small(f"say `{CALL} help` to open your own"), ephemeral=True)
            return
        picked = interaction.data["values"][0]
        await interaction.response.defer()
        await interaction.edit_original_response(view=card_for(
            interaction.client, interaction.user, None if picked == "all" else int(picked)))


def card_for(client, who: discord.User | discord.Member, shown: int | None = None) -> ui.LayoutView:
    owner, in_server = who.id == config.OWNER_ID, isinstance(who, discord.Member)
    staff = owner or in_server and is_mod(client.store, who)
    return card(staff, owner, in_server, client.user.display_avatar.url, who.id, shown)


def links() -> list[ui.Button]:
    return [cards.button(label, icon, url=url) for label, icon, url in config.LINKS]


def card(staff: bool, owner: bool, in_server: bool, picture: str = "", by: int = 0, shown: int | None = None) -> ui.LayoutView:
    title = f"🔮 What {NAME} can do"
    if not staff:
        return cards.card(
            title, f"Talk to me by saying **{CALL}** in your message, replying to me or mentioning me.\n\n"
                   "You can chat with me, ask me about this server, vote in my polls and join my giveaways. "
                   "Running the server is only for its staff.\n\n"
                   f"Did someone cross a line? Reply to their message with this, and the staff gets it:\n"
                   f"{to_copy('report this')}",
            footer=f"To delete what I saved about you, say \"{CALL} delete my data\"", thumbnail=picture, buttons=links())
    rows = [[HelpMenu(by, owner, shown)], *([links()] if config.LINKS else [])]
    if shown is not None and (owner or not SECTIONS[shown][4]):
        heading, covers, examples, _, _ = SECTIONS[shown]
        return cards.card(heading, f"{covers}\n" + "\n".join(map(to_copy, examples)),
                          footer="Only examples. Say it your way.", buttons=rows)
    return cards.card(
        title, f"No commands to memorize. Start with **{CALL}** and say it your way. "
               "Pick a topic below for examples you can copy."
               + ("" if in_server else "\nSay them in a server, not here in DMs."),
        sections=[("", "\n".join(f"**{heading}**\n{covers}" for heading, covers, _, _, owner_only in SECTIONS
                                 if owner or not owner_only))],
        footer="You can only do what your own Discord permissions allow. Risky things ask first.", thumbnail=picture,
        buttons=rows)
