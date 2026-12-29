""""yahoo setup": a card with menus for the settings that matter most, and with what's in Yahoo's way.

Needs no AI. Every change goes through the same tools, checks and log as a typed command.
"""

import re
import time

import discord
from discord import ui

from . import config
from .actions import risky, settings
from .automod import RULES
from .cards import button, small
from .emojis import brand
from .help import plain
from .toolkit import TOOLS, is_mod, pressed, to_them

ASKED = re.compile(
    r"((open|show|start|run|do|see|change) )?(me )?((your|ur|the|this|server|bot) )*(setup|set up|settings?|config)"
    r"( (menu|card|page|panel))?"
    r"|(help me )?set (yourself|urself|you|u|everything|the server|this server) up"
    r"|(help me )?set up (yourself|urself|you|u|everything|the bot|the server|this server)")

# Name in the custom ID → heading, its line in settings(), the tool behind it, what it's for
PARTS = {
    "log": ("📋 Log channel", "Log channel", "set_log_channel",
            "Everything I do gets written there. Reports from members land there too."),
    "staff": ("👮 Who can command me", "Trusted mod roles", "trust_role",
              "You always can. People with these roles can too, as far as their own Discord permissions go."),
    "welcome": ("👋 Welcome channel", "Welcome messages", "set_welcome",
                f"New members get a message there. To write your own, say "
                f"`{config.TRIGGER_WORD} welcome new people with: hey {{member}}!`"),
    "automod": ("🛡️ Automatic moderation", "Automatic moderation", "set_automod",
                "The first time I delete it and tell them. After that I mute them, longer each time. "
                "Staff is left alone."),
}
RULE_LABELS = {
    "spam": ("Spam", "Floods, the same message over and over, mass mentions"),
    "scams": ("Scam links", "Fake Discord and Steam sites, free Nitro traps"),
    "invites": ("Invites", "Links to other servers"),
    "raids": ("Raid alerts", "Tells you when many people join at once"),
    "warnings": ("Mutes for warnings", "People who collect warnings get muted"),
}
CHANNEL_KINDS = [discord.ChannelType.text, discord.ChannelType.news]
MAX_ROLES = 25      # what fits in one of Discord's menus


def is_asked(said: str) -> bool:
    """Only for the card itself: "set up a poll" is for the AI."""
    return bool(ASKED.fullmatch(plain(said)))


# ── What's in the way ────────────────────────────────────────────────────────

def common_roles(guild: discord.Guild) -> list[discord.Role]:
    """Everyone, and the ordinary roles that a lot of people have. What these may do, most members may."""
    many = len(guild.members) / 3
    return [r for r in guild.roles if r.is_default() or not (r.managed or risky(r)) and len(r.members) > many]


def is_public(channel) -> bool:
    return any(channel.permissions_for(r).view_channel for r in common_roles(channel.guild))


def can_write(channel, who) -> bool:
    have = channel.permissions_for(who)
    return have.view_channel and have.send_messages


def some_of(things: list) -> str:
    names = ", ".join(t.mention for t in things[:6])
    return f"{names} and {len(things) - 6} more" if len(things) > 6 else names


def obstacles(guild: discord.Guild, store) -> list[str]:
    me, found = guild.me, []
    # Staff and bots above Yahoo are meant to be there
    above = [r for r in sorted(guild.roles, reverse=True) if r > me.top_role and not r.managed and not risky(r)]
    if above:
        found.append(f"These roles are above mine, so I can't manage them or the people who have them: {some_of(above)}. "
                     "Drag my role up in **Server Settings > Roles**.")
    level = [m for m in me.top_role.members if m.top_role == me.top_role and not (m.bot or m == me)]
    if level:
        found.append(f"My highest role is also theirs, so I can't act on them: {some_of(level)}. "
                     "Give me a role of my own above it.")
    needed = sorted({p for t in TOOLS.values() for p in t.perms})
    missing = [p.replace("_", " ") for p in needed if not getattr(me.guild_permissions, p)]
    if missing:
        found.append(f"I'm missing permissions: {', '.join(missing)}. Turn them on for my role in "
                     "**Server Settings > Roles**.")
    ordinary = common_roles(guild)
    shut = [c for c in guild.text_channels if not can_write(c, me) and any(can_write(c, r) for r in ordinary)]
    if shut:
        found.append(f"Members can write in these channels, but I can't: {some_of(shut)}.")
    log_channel = guild.get_channel(store.get(guild.id, "log_channel") or 0)
    welcome_in = guild.get_channel((store.get(guild.id, "welcome") or {}).get("channel", 0))
    for channel, use in ((log_channel, "log"), (welcome_in, "welcome")):
        if channel and not can_write(channel, me):
            found.append(f"I can't write in {channel.mention}, your {use} channel.")
    if log_channel and is_public(log_channel):
        found.append(f"Members can see {log_channel.mention}, your log channel, and reports land there. To change that, say "
                     f"`{config.TRIGGER_WORD} make {log_channel.name} private`.")
    return found


# ── The card ─────────────────────────────────────────────────────────────────

class SetupItem(ui.DynamicItem[ui.Item], template=r"setup:(?P<what>[a-z]+):(?P<by>\d+):\d+"):
    """A menu or button on the card. All it needs is in its ID, so it still works after a restart."""

    def __init__(self, item: ui.Item, what: str, by: int):
        super().__init__(item)
        self.what, self.by = what, by

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(item, match["what"], int(match["by"]))

    async def interaction_check(self, interaction) -> bool:
        if interaction.user.id == self.by and is_mod(interaction.client.store, interaction.user):
            return True
        await interaction.response.send_message(
            view=small(f"not your call. staff can say `{config.TRIGGER_WORD} setup` to open their own"), ephemeral=True)
        return False

    async def callback(self, interaction):
        await interaction.response.defer()
        guild, store, problems = interaction.guild, interaction.client.store, []
        async with interaction.client.lock_for(interaction.message.id):
            for name, args in changes(self.what, interaction.data.get("values", []), guild, store):
                result = await pressed(interaction).call(name, args)
                if result.startswith("ERROR"):
                    problems.append(to_them(result))
            await interaction.edit_original_response(
                view=card(guild, store, interaction.user, closed=self.what == "done"))
        if problems:
            await interaction.followup.send(view=small("\n".join(dict.fromkeys(problems))), ephemeral=True)


def item(kind, what: str, by: int, **looks) -> SetupItem:
    # Never the same ID twice, or Discord could go on showing a choice that was refused
    return SetupItem(kind(custom_id=f"setup:{what}:{by}:{time.time_ns() // 10**6 % 10**9}", **looks), what, by)


def trusted(guild, store) -> list[discord.Role]:
    return [r for r in map(guild.get_role, store.get(guild.id, "trusted_roles", [])) if r][:MAX_ROLES]


def menu(what: str, guild, store, by: int) -> SetupItem:
    if what == "staff":
        return item(ui.RoleSelect, what, by, placeholder="Only you. Pick roles", min_values=0, max_values=MAX_ROLES,
                    default_values=trusted(guild, store))
    if what == "automod":
        on = store.get(guild.id, "automod", {})
        return item(ui.Select, what, by, placeholder="Off. Pick what I should deal with", min_values=0,
                    max_values=len(RULES), options=[
                        discord.SelectOption(label=label, value=rule, description=about, default=bool(on.get(rule)))
                        for rule, (label, about) in RULE_LABELS.items()])
    saved = store.get(guild.id, "log_channel") if what == "log" else (store.get(guild.id, "welcome") or {}).get("channel")
    now = guild.get_channel(saved or 0)
    return item(ui.ChannelSelect, what, by, placeholder="Off. Pick a channel", min_values=0,
                channel_types=CHANNEL_KINDS, default_values=[now] if now else [])


def changes(what: str, picked: list[str], guild, store) -> list[tuple[str, dict]]:
    """The actions that turn what's saved into what was picked."""
    if what in ("log", "welcome"):
        return [(PARTS[what][2], {"on": bool(picked), "channel": picked[0] if picked else None})]
    if what == "staff":
        want, had = {int(i) for i in picked}, {r.id for r in trusted(guild, store)}
        return [("trust_role", {"role": str(i), "trusted": i in want}) for i in sorted(want ^ had)]
    if what == "automod":
        on = store.get(guild.id, "automod", {})
        new = [rule for rule in RULES if bool(on.get(rule)) != (rule in picked)]
        if len(new) == len(RULES) and len(picked) in (0, len(RULES)):
            new = ["all"]
        return [("set_automod", {"rule": rule, "on": rule in picked if rule != "all" else bool(picked)}) for rule in new]
    return []


def card(guild: discord.Guild, store, by: discord.Member, closed: bool = False) -> ui.LayoutView:
    now = settings(guild, store, lambda thing: thing.mention)
    box = ui.Container()

    def write(said: str):
        box.add_item(ui.TextDisplay(brand(said)))

    write(f"## ⚙️ {config.BOT_NAME} setup" + ("" if closed else "\nPick from the menus. Every change is saved right away."))
    for what, (heading, setting, tool, about) in PARTS.items():
        if closed or (TOOLS[tool].owner_only and by.id != config.OWNER_ID):
            write(f"**{heading}** · {now[setting]}")
        else:
            if what == "log" and now[setting] == "none":
                about += f" No channel for it yet? Say `{config.TRIGGER_WORD} make a private channel called mod-log`."
            write(f"**{heading}**\n-# {about}")
            box.add_item(ui.ActionRow(menu(what, guild, store, by.id)))
    box.add_item(ui.Separator())
    in_the_way = obstacles(guild, store)
    write("\n".join(["**🚧 In my way**", *(f"- {line}" for line in in_the_way)]) if in_the_way
          else "**✅ Nothing's in my way**")
    in_menus = {setting for _, setting, _, _ in PARTS.values()}
    rest = [f"-# {name} · {value}" for name, value in now.items() if name not in in_menus]
    write("\n".join(["**💬 For these, just tell me**", *rest]))
    if closed:
        write(f"-# Say `{config.TRIGGER_WORD} setup` to change something")
    else:
        box.add_item(ui.Separator())
        box.add_item(ui.ActionRow(
            item(button, "check", by.id, label="Check again", icon="🔄"),
            item(button, "done", by.id, label="Done", icon="✅", style=discord.ButtonStyle.success)))
    return ui.LayoutView(timeout=None).add_item(box)
