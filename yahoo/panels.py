"""Cards that stay in a channel with buttons for everyone: picking roles, and tickets to reach the staff. No AI."""

import logging
import time

import discord
from discord import ui

from . import cards, config
from .actions import check_runs_server, check_stays, risky
from .setup_card import is_public
from .toolkit import TROUBLE, Context, ToolError, explain, flag, is_mod, pressed, safe, text, tool

log = logging.getLogger("yahoo.panels")

MOST_ROLES = 25         # five rows of five buttons


async def only_them(interaction, said: str):
    """An answer that nobody else sees."""
    send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await send(view=cards.small(said), ephemeral=True)


# ── Picking roles ────────────────────────────────────────────────────────────

class RoleButton(ui.DynamicItem[ui.Button], template=r"role:(?P<role>\d+):(?P<one>[01])"):
    """Gives the role, or takes it off again. All it needs is in its ID, so it still works after a restart."""

    def __init__(self, role: int, one: bool, name: str = "role"):
        super().__init__(cards.button(name[:80], "🎭", custom_id=f"role:{role}:{int(one)}"))
        self.role_id, self.one = role, one

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["role"]), match["one"] == "1")

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, store = interaction.guild, interaction.client.store
        async with interaction.client.lock_for(("roles", guild.id, interaction.user.id)):
            member, role = guild.get_member(interaction.user.id) or interaction.user, guild.get_role(self.role_id)
            # Checked again now: the role may have gained powers since the card was made.
            if not role or role.managed or risky(role) or role >= guild.me.top_role:
                await only_them(interaction, "i can't hand that role out any more. tell the staff")
                return
            has = role in member.roles
            others = [r for r in member.roles if r.id in self.on_the_card(interaction) and r != role
                      and r < guild.me.top_role] if self.one and not has else []
            why = f"picked it on a card via {config.BOT_NAME}"
            try:
                if has:
                    await member.remove_roles(role, reason=why)
                else:
                    await member.add_roles(role, reason=why)
                    if others:
                        await member.remove_roles(*others, reason=why)
            except TROUBLE as e:
                log.warning("couldn't change a role in %s: %r", guild, e)
                await only_them(interaction, explain(e))
                return
            for changed in (role, *others):     # a time limit from an earlier command is settled now
                store.set_timer(guild.id, f"role:{member.id}:{changed.id}", None)
        swapped = f", and no longer {', '.join(safe(r.name) for r in others)}" if others else ""
        await only_them(interaction, f"you don't have **{safe(role.name)}** any more" if has else
                        f"✅ you have **{safe(role.name)}** now{swapped}. press again to drop it")

    @staticmethod
    def on_the_card(interaction) -> set[int]:
        ids = (b.custom_id or "" for b in ui.LayoutView.from_message(interaction.message).walk_children()
               if isinstance(b, (ui.Button, RoleButton)))
        return {int(i.split(":")[1]) for i in ids if i.startswith("role:")}


@tool("Post a card with buttons where everyone picks their own roles. All the roles have to exist already.",
      {"roles": text("The roles, separated by |"), "title": text("Heading of the card, if they gave one"),
       "one_only": flag("True if people may have only one of them at a time")},
      required=["roles"], perms=["view_channel", "send_messages"], in_channel=True)
async def post_role_card(ctx: Context, channel, roles, title=None, one_only=False):
    ctx.check_perms(("manage_roles",))
    found, missing = [], []
    for name in filter(None, (n.strip() for n in roles.split("|"))):
        try:
            found.append(ctx.role(name))
        except ToolError as e:
            missing.append(str(e))
    if missing:
        raise ToolError(f"{'; '.join(missing)}. Roles that don't exist yet can be made with create_role")
    found = list(dict.fromkeys(found))
    if not 1 <= len(found) <= MOST_ROLES:
        raise ToolError(f"1 to {MOST_ROLES} roles fit on a card")
    for r in found:
        ctx.check_can_manage(r)
        if r.managed:
            raise ToolError(f"{r.name} belongs to a bot or integration, nobody can be given it")
        if risky(r):
            raise ToolError(f"{r.name} has mod powers, so I won't let people take it themselves")
    buttons = [RoleButton(r.id, one_only, r.name) for r in found]
    card = await channel.send(view=cards.card(
        f"🎭 {safe(' '.join((title or 'Pick your roles').split())[:200])}",
        "Press a button to get the role. Press it again to drop it."
        + ("\nYou can have one of these at a time." if one_only else ""),
        buttons=[buttons[i:i + 5] for i in range(0, len(buttons), 5)]))
    ctx.undo = ("delete_message", {"message": str(card.id), "channel": str(channel.id)})
    return f"posted a card in {channel.mention} to pick {', '.join(safe(r.name) for r in found)}"


# ── Tickets ──────────────────────────────────────────────────────────────────

def staff_of(guild: discord.Guild, store) -> list[discord.Member]:
    """Who is brought into a ticket. Admins can open all of them anyway."""
    staff = [m for m in guild.members if not m.bot and is_mod(store, m)][:config.TICKET_STAFF]
    return staff or [m for m in [guild.owner] if m]


def ticket_card(who: str, closed_by: str = "", opener: int = 0) -> ui.LayoutView:
    if closed_by:
        return cards.card("🎫 Ticket", f"Opened by {who}.", footer=f"Closed by {closed_by}")
    return cards.card("🎫 Ticket", f"{who}, write here what it's about. Only you and the staff can see this.",
                      buttons=[TicketButton("close", opener)])


class TicketButton(ui.DynamicItem[ui.Button], template=r"ticket:(?P<what>open|close):(?P<by>\d+)"):
    def __init__(self, what: str, by: int = 0):
        look = ("Open a ticket", "🎫", discord.ButtonStyle.primary) if what == "open" else (
            "Close", "🔒", discord.ButtonStyle.danger)
        super().__init__(cards.button(*look, custom_id=f"ticket:{what}:{by}"))
        self.what, self.by = what, by

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["what"], int(match["by"]))

    async def callback(self, interaction):
        await (self.open if self.what == "open" else self.close)(interaction)

    async def open(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        bot, guild, who = interaction.client, interaction.guild, interaction.user
        async with bot.lock_for(("ticket", guild.id, who.id)):
            saved = bot.store.get(guild.id, "tickets")
            if not saved or saved["message"] != interaction.message.id:
                await only_them(interaction, "tickets aren't open here any more. message the staff yourself")
                return
            running = guild.get_thread(bot.store.get(guild.id, "open_tickets", {}).get(str(who.id), 0))
            if running and not running.archived:
                await only_them(interaction, f"you already have one open: {running.mention}")
                return
            times, now = bot.ticket_times[who.id], time.monotonic()
            while times and now - times[0] > 3600:
                times.popleft()
            if len(times) >= config.TICKETS_PER_HOUR:
                await only_them(interaction, "that's a lot of tickets for one hour. try again later")
                return
            thread = None
            try:
                thread = await interaction.channel.create_thread(
                    name=f"ticket-{who.name}"[:100], type=discord.ChannelType.private_thread, invitable=False,
                    auto_archive_duration=10080, reason=f"ticket of {who.name} via {config.BOT_NAME}")
                staff = [m for m in staff_of(guild, bot.store) if m.id != who.id]
                # Being mentioned is what brings people into a private thread
                await thread.send(view=ticket_card(who.mention, opener=who.id), allowed_mentions=mentions([who]))
                if staff:
                    await thread.send(view=cards.small(f"👮 Staff: {' '.join(m.mention for m in staff)}"),
                                      allowed_mentions=mentions(staff))
            except TROUBLE as e:
                log.warning("couldn't open a ticket in %s: %r", guild, e)
                if thread:
                    try:
                        await thread.delete()
                    except TROUBLE:
                        pass
                await only_them(interaction, f"that didn't work: {explain(e)}. message the staff yourself")
                return
            times.append(now)
            remember_ticket(bot.store, guild.id, who.id, thread.id)
        await only_them(interaction, f"✅ your ticket is open: {thread.mention}")
        await note(interaction, f"opened a ticket: {thread.mention}")

    async def close(self, interaction):
        bot, thread, who = interaction.client, interaction.channel, interaction.user
        if not (who.id == self.by or is_mod(bot.store, who) or interaction.permissions.manage_threads):
            await only_them(interaction, "that's up to the staff, or whoever opened it")
            return
        await interaction.response.edit_message(view=ticket_card(f"<@{self.by}>", closed_by=safe(who.name)))
        remember_ticket(bot.store, interaction.guild.id, self.by, None)
        await note(interaction, f"closed the ticket {thread.mention}")
        # Locked, nobody can write in it any more, but it can still be read. Without the permission for that it's only
        # put away, and a new message brings it back.
        lock = {"locked": True} if interaction.app_permissions.manage_threads else {}
        try:
            await thread.edit(archived=True, **lock, reason=f"ticket closed by {who.name}")
        except TROUBLE as e:
            log.warning("couldn't close a ticket: %r", e)
            await only_them(interaction, f"i couldn't put it away: {explain(e)}")


def mentions(who: list) -> discord.AllowedMentions:
    return discord.AllowedMentions(everyone=False, roles=False, users=who)


def remember_ticket(store, guild_id: int, user_id: int, thread_id: int | None):
    """So that nobody has two at once."""
    now = {k: v for k, v in store.get(guild_id, "open_tickets", {}).items() if k != str(user_id)}
    store.set(guild_id, "open_tickets", {**now, str(user_id): thread_id} if thread_id else now)


async def note(interaction, what: str):
    """In the log channel, unless ordinary members can see who asked the staff for help there."""
    channel = interaction.guild.get_channel(interaction.client.store.get(interaction.guild.id, "log_channel") or 0)
    if channel and not is_public(channel):
        await pressed(interaction).post_log(what)


@tool("Post a card with a button that opens a private ticket with the staff, or turn tickets off.",
      {"on": flag("False to turn tickets off"), "message": text("What the card says, if they gave a text")},
      required=["on"], in_channel=True,
      perms=["view_channel", "send_messages", "create_private_threads", "send_messages_in_threads"])
async def set_tickets(ctx: Context, channel, on, message=None):
    check_runs_server(ctx)
    old = ctx.store.get(ctx.guild.id, "tickets")
    if not on and not old:
        raise ToolError("tickets are already off")
    if on:
        check_stays(channel)
        if not isinstance(channel, discord.TextChannel) or channel.is_news():
            raise ToolError("tickets only work in a normal text channel")
        said = (message or "Need help, or want to tell the staff something in private? Open a ticket.")[:1500]
        card = await channel.send(view=cards.card("🎫 Contact the staff", said, buttons=[TicketButton("open")]))
        ctx.store.set(ctx.guild.id, "tickets", {"channel": channel.id, "message": card.id, "text": said})
        ctx.undo = ("set_tickets", {"on": False})
    else:
        ctx.store.set(ctx.guild.id, "tickets", None)
        ctx.undo = ("set_tickets", {"on": True, "channel": str(old["channel"]), "message": old["text"]})
    before = ctx.guild.get_channel(old["channel"]) if old else None
    if before:
        try:
            await before.get_partial_message(old["message"]).delete()
        except TROUBLE:
            pass            # its button says that tickets aren't open there any more
    if not on:
        return "turned off tickets"
    return f"put the ticket button in {channel.mention}" + (
        "" if channel.permissions_for(ctx.guild.me).manage_threads else
        '. Without the "Manage Threads" permission I can put closed tickets away, but not lock them')
