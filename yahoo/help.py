""""yahoo help": a card with everything the bot can do. Written by hand, so it needs no AI."""

import re

import discord

from . import config
from .cards import PURPLE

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
    ("🎉 Community", "polls, giveaways, reminders, scheduled messages, welcomes, roles for new members",
     ["make a poll: movie night, Dune or Up?", "do a Nitro giveaway for 2 days",
      "remind me in 20 min to check the oven", "what's scheduled?", "cancel number 2",
      "welcome new people in #general", "give everyone who joins the Member role"],
     "create_poll start_giveaway end_giveaway reroll_giveaway schedule_message list_scheduled cancel_scheduled "
     "set_welcome set_auto_role", False),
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
      "set the ranks to Member, Helper, Mod", "log everything in #mod-log", "reply to everything in #bot-chat"],
     "trust_role set_rank_ladder set_log_channel set_always_on", True),
    ("↩️ Good to know", "undo, settings, pausing invites, timezone, forgetting a chat",
     ["undo that", "show your settings", "pause invites for an hour", "our timezone is London time", "forget this chat"],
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


def card(staff: bool, owner: bool, in_server: bool) -> discord.Embed:
    if not staff:
        embed = discord.Embed(
            title=f"What {NAME} can do", color=PURPLE,
            description=f"Talk to me by saying **{CALL}** in your message, replying to me or mentioning me.\n\n"
                        "You can chat with me, ask me about this server, vote in my polls and join my giveaways. "
                        "Running the server is only for its staff.\n\n"
                        f"Did someone cross a line? Reply **{CALL} report this** to their message and the staff gets it.")
        return embed.set_footer(text=f"Say \"{CALL} help\" to see this again")
    embed = discord.Embed(
        title=f"What {NAME} can do", color=PURPLE,
        description=f"No commands to memorize. Start with **{CALL}** and say it your way. These are only examples."
                    + ("" if in_server else "\nSay them in a server, not here in DMs."))
    for heading, covers, examples, _, owner_only in SECTIONS:
        if owner or not owner_only:
            embed.add_field(name=heading, inline=False,
                            value=f"{covers}\n" + "\n".join(f"> {CALL} {e}" for e in examples))
    return embed.set_footer(text="You can only do what your own Discord permissions allow. Risky things ask first.")


def as_text(embed: discord.Embed) -> str:
    """For channels where the bot may not send cards."""
    fields = "\n".join(f"**{f.name}**: {f.value.splitlines()[0]}" for f in embed.fields)
    return f"**{embed.title}**\n{embed.description}\n{fields}"[:2000]
