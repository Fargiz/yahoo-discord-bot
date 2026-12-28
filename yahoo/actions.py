"""Every action Yahoo can take. To teach it something new, add a function here.

The return value is the receipt the user sees, so write it in the past tense.
Raise ToolError to refuse. Permissions listed in @tool are checked beforehand.
"""

import datetime
import json

import discord

from . import config
from .automod import RULES
from .toolkit import (TROUBLE, VOICE, Context, ToolError, check_writable, choice, flag, id_in, number, safe, text,
                      tool)

MEMBER = text("Username, display name or ID")
ROLE = text("Role name")
REASON = text("Reason, if they gave one")
MESSAGE = text('Message label from CONTEXT such as "replied" or "#3", or a message ID')

RISKY_PERMISSIONS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels", "manage_messages",
    "manage_webhooks", "manage_threads", "manage_nicknames", "manage_expressions", "kick_members", "ban_members",
    "moderate_members", "mention_everyone",
)


def time_limit(what):
    return number(f"Only if they gave a time limit: minutes until {what}")


def minutes_text(minutes: int) -> str:
    for size, unit in ((1440, "day"), (60, "hour")):
        if minutes % size == 0:
            n = minutes // size
            return f"{n} {unit}{'s' if n > 1 else ''}"
    return f"{minutes} min"


def for_text(minutes: int | None) -> str:
    return f" for {minutes_text(minutes)}" if minutes else ""


def with_ping(ping: str, message: str) -> str:
    return message if ping in message else f"{ping} {message}"


# ── Looking things up ────────────────────────────────────────────────────────

@tool("Search members by part of a name, or list who has a role.",
      {"name": text("Part of a name"), "role": ROLE}, changes=False)
async def find_members(ctx: Context, name="", role=None):
    people = ctx.role(role).members if role else ctx.guild.members
    q = name.lower().lstrip("@")
    hits = [m for m in people if any(q in n.lower() for n in (m.name, m.display_name, m.global_name) if n)]
    lines = [f"{m.display_name} (username {m.name}), top role {m.top_role.name}" for m in hits[:25]]
    return f"{len(hits)} found\n" + "\n".join(lines)


@tool("List roles from highest to lowest, and the channels.", changes=False)
async def server_info(ctx: Context):
    roles = [r.name for r in sorted(ctx.guild.roles, reverse=True) if not r.is_default()]
    visible = [c for c in ctx.guild.channels if c.permissions_for(ctx.author).view_channel]
    return (f"Members: {ctx.guild.member_count}\nRoles, high to low: {', '.join(roles)[:2500]}\n"
            f"Channels: {', '.join(f'{c.name} ({c.type})' for c in visible)[:2500]}")


@tool("Show a member's roles, join date, timeout and warnings.", {"member": MEMBER},
      required=["member"], perms=["moderate_members"], changes=False)
async def member_info(ctx: Context, member):
    m = await ctx.member(member)
    warns = ctx.store.warnings(ctx.guild.id, m.id)
    return (f"{m.display_name} (username {m.name}, id {m.id})\n"
            f"Roles: {', '.join(r.name for r in m.roles[1:]) or 'none'}\n"
            f"Joined: {f'{m.joined_at:%Y-%m-%d}' if m.joined_at else 'unknown'}\nAccount made: {m.created_at:%Y-%m-%d}\n"
            f"Muted until: {m.timed_out_until if m.is_timed_out() else 'not muted'}\n"
            f"Warnings: {len(warns)} {[w['reason'] for w in warns[-5:]]}")


@tool("Show the last things Yahoo did in this server.", perms=["view_audit_log"], changes=False)
async def recent_actions(ctx: Context):
    rows = ctx.store.recent_actions(ctx.guild.id, 15)
    return "\n".join(f"<t:{r['at']}:R> {r['summary']}" for r in rows) or "nothing yet"


# ── Members ──────────────────────────────────────────────────────────────────

def mute_left(m: discord.Member) -> int:
    """Minutes left of the mute they have now, or 0."""
    return int((m.timed_out_until - discord.utils.utcnow()).total_seconds() // 60) + 1 if m.is_timed_out() else 0


def undo_mute(m: discord.Member) -> tuple[str, dict]:
    """Back to how it was before a mute, which can be an earlier mute. Ask before changing it."""
    left = min(mute_left(m), 28 * 1440)
    return ("mute_member", {"member": str(m.id), "minutes": left}) if left else ("unmute_member", {"member": str(m.id)})


@tool("Mute (timeout) a member. Up to 28 days.",
      {"member": MEMBER, "minutes": number("How long, in minutes. Default 10."), "reason": REASON},
      required=["member"], perms=["moderate_members"])
async def mute_member(ctx: Context, member, minutes=10, reason=None):
    if not 1 <= minutes <= 28 * 1440:
        raise ToolError("mutes go from 1 minute to 28 days")
    m = await ctx.member(member)
    ctx.check_can_act_on(m)
    if m.guild_permissions.administrator:
        raise ToolError("Discord doesn't allow muting admins")
    ctx.undo = undo_mute(m)
    await m.timeout(datetime.timedelta(minutes=minutes), reason=ctx.reason(reason))
    return f"muted {safe(m.name)} for {minutes_text(minutes)}"


@tool("Remove a member's mute.", {"member": MEMBER}, required=["member"], perms=["moderate_members"])
async def unmute_member(ctx: Context, member):
    m = await ctx.member(member)
    ctx.check_can_act_on(m)
    if not m.is_timed_out():
        raise ToolError(f"{m.name} isn't muted")
    ctx.undo = undo_mute(m)
    await m.timeout(None, reason=ctx.reason("unmuted"))
    return f"unmuted {safe(m.name)}"


@tool("Kick a member out of the server. They can rejoin.", {"member": MEMBER, "reason": REASON},
      required=["member"], perms=["kick_members"])
async def kick_member(ctx: Context, member, reason=None):
    m = await ctx.member(member)
    ctx.check_can_act_on(m)
    await ctx.confirm(f"kick **{safe(m.name)}**? reason: {safe(reason or 'none')}")
    await m.kick(reason=ctx.reason(reason))
    return f"kicked {safe(m.name)}"


@tool("Ban someone. Works by ID for people who already left.",
      {"member": MEMBER, "reason": REASON,
       "delete_days": number("Only if they asked to delete the person's messages too: from the last N days, up to 7"),
       "minutes": time_limit("they are unbanned")},
      required=["member"], perms=["ban_members"])
async def ban_member(ctx: Context, member, reason=None, delete_days=0, minutes=None):
    if not 0 <= delete_days <= 7:
        raise ToolError("delete_days goes from 0 to 7")
    user_id = id_in(member)
    try:
        target = await ctx.member(member)
    except ToolError:
        # An ID from outside the server is only accepted if the person typed it themselves.
        if not user_id or str(user_id) not in ctx.message.content:
            raise
        try:
            target = await ctx.client.fetch_user(user_id)
        except discord.NotFound:
            raise ToolError("that ID doesn't belong to anyone")
    else:
        ctx.check_can_act_on(target)
    extra = f" and delete their messages from the last {minutes_text(delete_days * 1440)}" if delete_days else ""
    await ctx.confirm(f"ban **{safe(target.name)}** (`{target.id}`){for_text(minutes)}{extra}? reason: {safe(reason or 'none')}")
    await ctx.guild.ban(target, reason=ctx.reason(reason), delete_message_seconds=delete_days * 86400)
    ctx.undo = ("unban_user", {"user": str(target.id)})
    ctx.later(f"ban:{target.id}", minutes, *ctx.undo)
    return f"banned {safe(target.name)}{for_text(minutes)}{extra.replace('and delete', 'and deleted')}"


@tool("Unban someone.", {"user": text("Username or ID")}, required=["user"], perms=["ban_members"])
async def unban_user(ctx: Context, user):
    user_id, name = id_in(user), user.lower().strip("@ ")
    if user_id:
        try:
            found = [(await ctx.guild.fetch_ban(discord.Object(user_id))).user]
        except discord.NotFound:
            found = []
    else:
        banned = [entry.user async for entry in ctx.guild.bans(limit=None)]
        found = ([u for u in banned if u.name.lower() == name]
                 or [u for u in banned if u.global_name and u.global_name.lower() == name])
    if not found:
        raise ToolError(f"'{user}' isn't on the ban list. Use their exact username or ID.")
    if len(found) > 1:
        names = ", ".join(f"{u.name} (id {u.id})" for u in found[:8])
        raise ToolError(f"several banned people are called '{user}': {names}. Ask which one, then use the id.")
    await ctx.guild.unban(found[0], reason=ctx.reason("unbanned"))
    ctx.later(f"ban:{found[0].id}", None)
    return f"unbanned {safe(found[0].name)}"


@tool("Give a member a warning. It's saved and sent to them by DM.", {"member": MEMBER, "reason": REASON},
      required=["member", "reason"], perms=["moderate_members"])
async def warn_member(ctx: Context, member, reason):
    m = await ctx.member(member)
    ctx.check_can_act_on(m)
    total = ctx.store.warn(ctx.guild.id, m.id, ctx.author.id, reason)
    try:
        await m.send(f"⚠️ You got a warning in **{safe(ctx.guild.name)}**: {reason}"[:2000])
        note = ""
    except discord.Forbidden:
        note = ", but their DMs are closed"
    except TROUBLE:
        note = ", but couldn't send them a DM"
    minutes = warning_mute(ctx, total)
    if minutes and minutes > mute_left(m) and not m.guild_permissions.administrator:
        undo = undo_mute(m)
        try:
            await m.timeout(datetime.timedelta(minutes=minutes), reason=ctx.reason(f"warning #{total}"))
            ctx.undo = undo
            note += f" and muted them for {minutes_text(minutes)}"
        except TROUBLE:
            note += ", but couldn't mute them"
    return f"warned {safe(m.name)} (warning #{total}){note}"


def warning_steps(ctx: Context) -> dict[int, int]:
    saved = ctx.store.get(ctx.guild.id, "warning_steps")
    return {int(k): v for k, v in saved.items()} if saved else config.WARNING_STEPS


def warning_mute(ctx: Context, total: int) -> int | None:
    """Minutes to mute for this many warnings. Past the last step, every new warning repeats it."""
    if not ctx.store.get(ctx.guild.id, "automod", {}).get("warnings"):
        return None
    steps = warning_steps(ctx)
    return steps.get(total) or (steps[max(steps)] if total > max(steps) else None)


def steps_text(steps: dict[int, int]) -> str:
    return ", ".join(f"{n} warnings = muted for {minutes_text(m)}" for n, m in sorted(steps.items()))


@tool("Delete all saved warnings of a member.", {"member": MEMBER}, required=["member"],
      perms=["moderate_members"])
async def clear_warnings(ctx: Context, member):
    m = await ctx.member(member)
    ctx.check_can_act_on(m)
    return f"cleared {ctx.store.clear_warnings(ctx.guild.id, m.id)} warnings of {safe(m.name)}"


@tool("Change a member's nickname (nick, rename). Leave nickname out to reset it.",
      {"member": MEMBER, "nickname": text("New nickname, up to 32 characters")},
      required=["member"], perms=["manage_nicknames"])
async def set_nickname(ctx: Context, member, nickname=None):
    m = await ctx.member(member)
    if m.id != ctx.author.id:
        ctx.check_can_act_on(m)
    ctx.undo = ("set_nickname", {"member": str(m.id), "nickname": m.nick})
    await m.edit(nick=nickname[:32] if nickname else None, reason=ctx.reason("nickname"))
    return f"set {safe(m.name)}'s nickname to {safe(nickname[:32])}" if nickname else f"reset {safe(m.name)}'s nickname"


@tool("Move a member to another voice channel, or disconnect them if no channel is given.",
      {"member": MEMBER, "to": text("Voice channel name")}, required=["member"], perms=["move_members"])
async def move_in_voice(ctx: Context, member, to=None):
    m = await ctx.member(member)
    if m.id != ctx.author.id:
        ctx.check_can_act_on(m)
    if not m.voice:
        raise ToolError(f"{m.name} isn't in voice")
    target = await ctx.channel(to, only=VOICE) if to else None
    if to and not isinstance(target, VOICE):
        raise ToolError(f"{target.name} isn't a voice channel")
    if target and not target.permissions_for(ctx.author).connect:
        raise ToolError("the person asking can't join that voice channel")
    if target:
        ctx.undo = ("move_in_voice", {"member": str(m.id), "to": str(m.voice.channel.id)})
    await m.move_to(target, reason=ctx.reason("voice"))
    return f"moved {safe(m.name)} to {safe(target.name)}" if target else f"disconnected {safe(m.name)} from voice"


@tool("Send a private message to a member.", {"member": MEMBER, "message": text("What to say")},
      required=["member", "message"], perms=["moderate_members"])
async def dm_member(ctx: Context, member, message):
    m = await ctx.member(member)
    try:
        await m.send(f"{message[:1800]}\n-# from {safe(ctx.author.name)} in {safe(ctx.guild.name)}")
    except discord.Forbidden:
        raise ToolError(f"{m.name}'s DMs are closed")
    return f"sent {safe(m.name)} a DM"


# ── Messages ─────────────────────────────────────────────────────────────────

@tool("Delete one message.", {"message": MESSAGE}, required=["message"],
      perms=["manage_messages"], in_channel=True)
async def delete_message(ctx: Context, channel, message):
    msg = await ctx.find_message(message, channel)
    try:
        await msg.delete()
    except discord.NotFound:
        raise ToolError("it's already gone")
    return f"deleted a message from {safe(msg.author.name)}"


# Notices inside threads. One of them would make Discord refuse the whole lot.
UNDELETABLE = (discord.MessageType.recipient_add, discord.MessageType.recipient_remove,
               discord.MessageType.thread_starter_message)


@tool("Delete (purge, clear) the last N messages, newest first. Can be limited to one member or to messages containing "
      "some text. Pinned messages are kept.",
      {"count": number("How many messages, 1 to 200"), "from_member": MEMBER,
       "containing": text("Only messages containing this text")},
      required=["count"], perms=["manage_messages", "read_message_history"], in_channel=True)
async def delete_messages(ctx: Context, channel, count, from_member=None, containing=None):
    if not 1 <= count <= 200:
        raise ToolError("i can delete 1 to 200 at a time")
    who = None
    if from_member:
        # People who left can still be cleaned up by ID.
        who = id_in(from_member) or (await ctx.member(from_member)).id
    cutoff = discord.utils.utcnow() - datetime.timedelta(days=14) + datetime.timedelta(minutes=5)
    before = ctx.message if channel.id == ctx.message.channel.id else None
    found = []
    async for msg in channel.history(limit=1000, before=before):
        if msg.created_at < cutoff:     # Discord can't bulk delete older ones
            break
        if msg.pinned or (who and msg.author.id != who) or msg.type in UNDELETABLE:
            continue
        if containing and containing.lower() not in msg.content.lower():
            continue
        found.append(msg)
        if len(found) == count:
            break
    if not found:
        raise ToolError("found no matching messages from the last 14 days")
    if len(found) > config.PURGE_CONFIRM_ABOVE:
        await ctx.confirm(f"delete **{len(found)}** messages in {channel.mention}?")
    for i in range(0, len(found), 100):
        ctx.touched = True
        await channel.delete_messages(found[i:i + 100], reason=ctx.reason("cleanup"))
    return f"deleted {len(found)} message{'s' if len(found) > 1 else ''} in {channel.mention}"


@tool("Pin a message, or unpin it.", {"message": MESSAGE, "unpin": flag("True to unpin")},
      required=["message"], perms=["pin_messages"], in_channel=True)
async def pin_message(ctx: Context, channel, message, unpin=False):
    msg = await ctx.find_message(message, channel)
    await (msg.unpin if unpin else msg.pin)(reason=ctx.reason("pin"))
    ctx.undo = ("pin_message", {"message": str(msg.id), "unpin": not unpin, "channel": str(channel.id)})
    return f"{'unpinned' if unpin else 'pinned'} a message from {safe(msg.author.name)}"


@tool("Post (say, tell, announce) a message in a channel as Yahoo, optionally pinging everyone or everyone online "
      "(here).",
      {"message": text("What to post"), "ping": choice("Who to ping", "none", "everyone", "here")},
      perms=["view_channel", "send_messages"], in_channel=True)
async def send_message(ctx: Context, channel, message="", ping="none"):
    if ping != "none":
        for m in (ctx.author, ctx.guild.me):
            if not channel.permissions_for(m).mention_everyone:
                raise ToolError(f"{m.name} isn't allowed to ping {ping} there")
        await ctx.confirm(f"ping @{ping} in {channel.mention}?")
        message = with_ping(f"@{ping}", message)
    if not message.strip():
        raise ToolError("what should i say?")
    await channel.send(message[:2000], allowed_mentions=discord.AllowedMentions(
        everyone=ping != "none", users=False, roles=False))
    return f"posted in {channel.mention}" + (f" and pinged {ping}" if ping != "none" else "")


# ── Channels ─────────────────────────────────────────────────────────────────

# What a lock takes away. Without the thread permissions people would simply go on in a thread.
TYPING = ("send_messages", "send_messages_in_threads", "create_public_threads", "create_private_threads")


def lock_perms(channel) -> tuple[str, ...]:
    """The one that decides whether it counts as locked comes first."""
    if isinstance(channel, VOICE):
        return ("connect", *TYPING)
    return (*TYPING, "connect") if isinstance(channel, discord.CategoryChannel) else TYPING


def let_in(channel, perm: str) -> list[discord.Role]:
    """Roles a lock has to stop: everyone, and any role this channel gives the permission to.
    That beats what everyone is denied. Staff and bots keep theirs."""
    everyone = channel.guild.default_role
    roles = [] if getattr(channel.overwrites_for(everyone), perm) is False else [everyone]
    for role, rule in channel.overwrites.items():
        if isinstance(role, discord.Role) and not role.is_default() and getattr(rule, perm) and not (
                rule.manage_messages or role.permissions.manage_messages or role.permissions.administrator
                or role.is_bot_managed()):
            roles.append(role)
    return roles


def before_lock(ctx: Context, channel) -> dict:
    """The old permissions by role ID, saved by lock_channel. Empty if someone unlocked it by hand since."""
    saved = ctx.store.get(ctx.guild.id, f"unlock:{channel.id}", {})
    if not isinstance(saved, dict):         # older versions only kept this one value, for everyone
        saved = {str(ctx.guild.id): {"send_messages": saved}}
    for role in map(ctx.guild.get_role, map(int, saved)):
        if role and any(getattr(channel.overwrites_for(role), perm) is not False
                        for perm in saved[str(role.id)] if perm != "new"):
            return {}
    return saved


@tool("Lock (close) a channel so regular members can't type.", {"minutes": time_limit("it unlocks")},
      perms=["manage_channels", "manage_roles"], in_channel=True)
async def lock_channel(ctx: Context, channel, minutes=None):
    if isinstance(channel, discord.Thread):
        raise ToolError("that's a thread, i can only lock channels")
    me, everyone, have = ctx.guild.me, ctx.guild.default_role, channel.permissions_for(ctx.guild.me)
    main = lock_perms(channel)[0]
    if not let_in(channel, main):
        raise ToolError(f"{channel.name} is already locked")
    if not getattr(have, main):     # Discord only lets a bot change permissions it has itself
        raise ToolError(f"I can't lock it because I don't have the '{main.replace('_', ' ')}' permission there")
    perms = [perm for perm in lock_perms(channel) if getattr(have, perm)]
    separate = sum(not c.permissions_synced for c in getattr(channel, "channels", []))      # in a category

    rules, saved = channel.overwrites, before_lock(ctx, channel)
    changes = {everyone: dict.fromkeys(perms, False)}
    for perm in perms:
        for role in let_in(channel, perm):
            changes.setdefault(role, {})[perm] = False
    if not have.administrator:      # so Yahoo can still talk here, and hand everything back later
        changes = {me: dict.fromkeys(perms, True), **changes}
    for target, change in changes.items():
        old = {perm: getattr(channel.overwrites_for(target), perm) for perm in change}
        saved[str(target.id)] = {"new": target not in rules, **old, **saved.get(str(target.id), {})}
    ctx.store.set(ctx.guild.id, f"unlock:{channel.id}", saved)      # first, so it can always be put back

    missed = []
    for target, change in changes.items():
        rule = channel.overwrites_for(target)
        rule.update(**change)
        try:
            await channel.set_permissions(target, overwrite=rule, reason=ctx.reason("lock"))
        except discord.Forbidden:
            if target in (me, everyone):
                raise
            missed.append(target.name)
            del saved[str(target.id)]
            ctx.store.set(ctx.guild.id, f"unlock:{channel.id}", saved)
    ctx.undo = ("unlock_channel", {"channel": str(channel.id)})
    ctx.later(f"lock:{channel.id}", minutes, *ctx.undo)
    note = f", but couldn't stop {safe(', '.join(missed))}" if missed else ""
    if separate:
        note += f", except {separate} channel{'s with their' if separate > 1 else ' with its'} own permissions"
    return f"locked {channel.mention}{for_text(minutes)}{note}"


@tool("Unlock (open) a locked channel.", perms=["manage_channels", "manage_roles"], in_channel=True)
async def unlock_channel(ctx: Context, channel):
    if isinstance(channel, discord.Thread):
        raise ToolError("that's a thread, i can only unlock channels")
    me, everyone, saved = ctx.guild.me, ctx.guild.default_role, before_lock(ctx, channel)
    if not saved:       # locked by hand, or not at all. A channel only some roles may type in isn't locked.
        shut = [p for p in ("send_messages", "connect") if getattr(channel.overwrites_for(everyone), p) is False]
        if not shut or any(let_in(channel, perm) for perm in shut):
            raise ToolError(f"{channel.name} isn't locked")
        saved = {str(everyone.id): dict.fromkeys(shut)}
    for target_id in sorted(saved, key=lambda i: int(i) == me.id):      # Yahoo last: it needs its own for the rest
        target = me if int(target_id) == me.id else ctx.guild.get_role(int(target_id))
        if target:
            rule, old = channel.overwrites_for(target), dict(saved[target_id])
            new = old.pop("new", False)
            rule.update(**{perm: value for perm, value in old.items() if getattr(rule, perm) is (target == me)})
            await channel.set_permissions(target, overwrite=None if new and rule.is_empty() else rule,
                                          reason=ctx.reason("unlock"))
        saved = {i: old for i, old in saved.items() if i != target_id}
        ctx.store.set(ctx.guild.id, f"unlock:{channel.id}", saved)      # if it stops halfway, the rest is still known
    ctx.undo = ("lock_channel", {"channel": str(channel.id), "minutes": ctx.time_left(f"lock:{channel.id}")})
    ctx.later(f"lock:{channel.id}", None)
    return f"unlocked {channel.mention}"


@tool("Set slowmode (slow mode).", {"seconds": number("Seconds between messages, 0 turns it off, max 21600"),
                         "minutes": time_limit("it goes back to how it was")},
      required=["seconds"], perms=["manage_channels"], in_channel=True)
async def set_slowmode(ctx: Context, channel, seconds, minutes=None):
    if not 0 <= seconds <= 21600:
        raise ToolError("slowmode goes from 0 to 21600 seconds (6 hours)")
    key, now = f"slowmode:{channel.id}", channel.slowmode_delay
    # If the current one is temporary too, it ends at what was there before that.
    running = ctx.store.timer(ctx.guild.id, key)
    normal = running["args"]["seconds"] if running else now
    ctx.undo = ("set_slowmode", {"seconds": now, "channel": str(channel.id), "minutes": ctx.time_left(key)})
    await channel.edit(slowmode_delay=seconds, reason=ctx.reason("slowmode"))
    ctx.later(key, minutes, "set_slowmode", {"seconds": normal, "channel": str(channel.id)})
    return f"set slowmode to {seconds}s in {channel.mention}{for_text(minutes)}" if seconds else f"turned off slowmode in {channel.mention}"


@tool("Rename a channel or change its topic.",
      {"name": text("New name"), "topic": text('New topic, or "none" to clear it')},
      perms=["manage_channels"], in_channel=True)
async def edit_channel(ctx: Context, channel, name=None, topic=None):
    changes, old = {}, channel.name
    if name:
        changes["name"] = name[:100]
    if topic:
        if not isinstance(channel, (discord.TextChannel, discord.ForumChannel)):
            raise ToolError("that kind of channel has no topic")
        changes["topic"] = "" if topic.lower() == "none" else topic[:1024]
    if not changes:
        raise ToolError("what should change, the name or the topic?")
    ctx.undo = ("edit_channel", {"channel": str(channel.id), "name": old if name else None,
                                 "topic": (channel.topic or "none") if topic else None})
    await channel.edit(**changes, reason=ctx.reason("edit channel"))
    parts = [f"renamed #{safe(old)} to {channel.mention}"] if name else []
    if topic:
        parts.append(f"changed the topic of {channel.mention}")
    return " and ".join(parts)


@tool("Create a text or voice channel.",
      {"name": text("Channel name"), "kind": choice("Type, default text", "text", "voice"),
       "category": text("Category to put it in")},
      required=["name"], perms=["manage_channels"])
async def create_channel(ctx: Context, name, kind="text", category=None):
    parent = await ctx.channel(category, only=discord.CategoryChannel) if category else None
    if parent and not isinstance(parent, discord.CategoryChannel):
        raise ToolError(f"{parent.name} isn't a category")
    make = ctx.guild.create_voice_channel if kind == "voice" else ctx.guild.create_text_channel
    made = await make(name[:100], category=parent, reason=ctx.reason("create channel"))
    ctx.undo = ("delete_channel", {"name": str(made.id)})
    return f"created {made.mention}"


@tool("Delete a whole channel forever.", {"name": text("Exact channel name")}, required=["name"],
      perms=["manage_channels"])
async def delete_channel(ctx: Context, name):
    channel = await ctx.channel(name, strict=True)
    if not channel.permissions_for(ctx.author).manage_channels:
        raise ToolError("the person asking can't manage that channel")
    if channel.id == ctx.message.channel.id:
        raise ToolError("i can't delete the channel we're talking in. Ask from another one.")
    await ctx.confirm(f"delete {channel.mention} (**{safe(channel.name)}**) and everything in it? can't be undone")
    await channel.delete(reason=ctx.reason("delete channel"))
    return f"deleted the channel {safe(channel.name)}"


# ── Roles ────────────────────────────────────────────────────────────────────

async def check_grantable(ctx: Context, role: discord.Role, member: discord.Member):
    if role.managed:
        raise ToolError(f"{role.name} belongs to a bot or integration, it can't be given out")
    ctx.check_can_manage(role)
    risky = [p.replace("_", " ") for p in RISKY_PERMISSIONS if getattr(role.permissions, p)]
    if risky:
        await ctx.confirm(f"give **{safe(member.name)}** the **{safe(role.name)}** role? it can: {', '.join(risky)}")


@tool("Give a role to a member (add it).", {"member": MEMBER, "role": ROLE, "minutes": time_limit("it's taken away")}, required=["member", "role"],
      perms=["manage_roles"])
async def give_role(ctx: Context, member, role, minutes=None):
    m, r = await ctx.member(member), ctx.role(role)
    if r in m.roles:
        raise ToolError(f"{m.name} already has {r.name}")
    await check_grantable(ctx, r, m)
    await m.add_roles(r, reason=ctx.reason("role"))
    ctx.undo = ("take_role", {"member": str(m.id), "role": str(r.id)})
    ctx.later(f"role:{m.id}:{r.id}", minutes, *ctx.undo)
    return f"gave {safe(m.name)} the {safe(r.name)} role{for_text(minutes)}"


@tool("Take a role away from a member (remove it).", {"member": MEMBER, "role": ROLE}, required=["member", "role"],
      perms=["manage_roles"])
async def take_role(ctx: Context, member, role):
    m, r = await ctx.member(member), ctx.role(role)
    if r not in m.roles:
        raise ToolError(f"{m.name} doesn't have {r.name}")
    ctx.check_can_manage(r)
    await m.remove_roles(r, reason=ctx.reason("role"))
    key = f"role:{m.id}:{r.id}"
    ctx.undo = ("give_role", {"member": str(m.id), "role": str(r.id), "minutes": ctx.time_left(key)})
    ctx.later(key, None)
    return f"took the {safe(r.name)} role from {safe(m.name)}"


@tool("Promote or demote a person one step on the server's rank ladder.",
      {"member": MEMBER, "direction": choice("Up or down", "up", "down")},
      required=["member", "direction"], perms=["manage_roles"])
async def promote_member(ctx: Context, member, direction):
    ladder = [r for r in map(ctx.guild.get_role, ctx.store.get(ctx.guild.id, "rank_ladder", [])) if r]
    if not ladder:
        raise ToolError("no rank ladder yet. The owner can say something like "
                        "'set the ranks to Member, Helper, Mod', lowest first.")
    m = await ctx.member(member)
    ctx.check_can_act_on(m)
    held = [i for i, r in enumerate(ladder) if r in m.roles]
    now = max(held, default=-1)
    new = now + (1 if direction == "up" else -1)
    if new >= len(ladder):
        raise ToolError(f"{m.name} is already at the top rank, {ladder[-1].name}")
    if now == -1 and direction == "down":
        raise ToolError(f"{m.name} has no rank to lose")
    target = ladder[new] if new >= 0 else None
    old = [ladder[i] for i in held if i != new]
    for r in old:
        ctx.check_can_manage(r)
    if target and target not in m.roles:
        await check_grantable(ctx, target, m)
        await m.add_roles(target, reason=ctx.reason("rank"))
        ctx.touched = True
    if old:
        await m.remove_roles(*old, reason=ctx.reason("rank"))
    ctx.undo = ("promote_member", {"member": str(m.id), "direction": "down" if direction == "up" else "up"})
    word = "promoted" if direction == "up" else "demoted"
    return f"{word} {safe(m.name)} to {safe(target.name)}" if target else f"removed {safe(m.name)}'s rank"


def reordered(roles: list, role, direction: str, steps: int = 1, other=None) -> list:
    """`roles` is lowest first. Returns the new order."""
    rest = [r for r in roles if r != role]
    if direction in ("above", "below"):
        at = rest.index(other) + (direction == "above")
    else:
        at = roles.index(role) + (steps if direction == "up" else -steps)
        at = max(0, min(at, len(rest)))
    return rest[:at] + [role] + rest[at:]


def new_positions(order: list, limit: int) -> dict:
    """The positions that put roles in this order, lowest first, all below `limit`. Servers can have gaps,
    and roles that share a position: there the one with the lower ID counts as higher."""
    for slots in (sorted(r.position for r in order), [1] * len(order)):     # the ones in use, or else from the bottom up
        places, at, below = {}, 0, None
        for r, slot in zip(order, slots):
            at = max(slot, at if below and r.id < below.id else at + 1)
            places[r], below = at, r
        if at < limit:
            return {r: at for r, at in places.items() if at != r.position}
    raise ToolError("there's no free spot there. Drag the role in Server Settings > Roles instead")


@tool("Move a role in the server's role list: up or down by some steps, or right above/below another role.",
      {"role": ROLE, "direction": choice("Where to", "up", "down", "above", "below"),
       "steps": number("Steps for up/down, default 1"), "other_role": text("Role to compare with, for above/below")},
      required=["role", "direction"], perms=["manage_roles"])
async def move_role(ctx: Context, role, direction, steps=1, other_role=None):
    r = ctx.role(role)
    ctx.check_can_manage(r)
    other = None
    if direction in ("above", "below"):
        if not other_role:
            raise ToolError(f"{direction} which role?")
        other = ctx.role(other_role)
        if other == r:
            raise ToolError("that's the same role")
        ctx.check_can_manage(other)
    elif steps < 1:
        raise ToolError("steps must be 1 or more")

    limits = [ctx.guild.me.top_role]
    if ctx.author.id != ctx.guild.owner_id:
        limits.append(ctx.author.top_role)
    movable = [x for x in sorted(ctx.guild.roles) if not x.is_default() and x < min(limits)]
    order = reordered(movable, r, direction, steps, other)
    if order == movable:
        raise ToolError(f"{r.name} is already as far {direction} as it can go")
    await ctx.guild.edit_role_positions(new_positions(order, min(limits).position), reason=ctx.reason("move role"))
    was = movable.index(r)
    ctx.undo = ("move_role", {"role": str(r.id), "direction": "above" if was else "below",
                              "other_role": str(movable[was - 1 if was else 1].id)})
    at = order.index(r)
    where = f"above {safe(order[at - 1].name)}" if at else "to the bottom"
    return f"moved the {safe(r.name)} role {where}"


def parse_color(value: str) -> discord.Colour:
    named = getattr(discord.Colour, value.lower().replace(" ", "_"), None)
    if value.lower() in ("red", "blue", "green", "gold", "orange", "purple", "magenta", "teal", "pink", "yellow"):
        return named()
    try:
        return discord.Colour.from_str(value if value.startswith("#") else f"#{value}")
    except ValueError:
        raise ToolError("give the color as a hex code like #ff8800")


@tool("Create a role with no special permissions.",
      {"name": text("Role name"), "color": text("Hex code like #ff8800"),
       "show_separately": flag("Show its members separately in the member list")},
      required=["name"], perms=["manage_roles"])
async def create_role(ctx: Context, name, color=None, show_separately=False):
    if discord.utils.find(lambda r: r.name.lower() == name.lower(), ctx.guild.roles):
        raise ToolError(f"there's already a role called {name}")
    r = await ctx.guild.create_role(
        name=name[:100], colour=parse_color(color) if color else discord.Colour.default(),
        hoist=show_separately, permissions=discord.Permissions.none(), reason=ctx.reason("create role"))
    ctx.undo = ("delete_role", {"role": str(r.id)})
    return f"created the {safe(r.name)} role"


@tool("Change a role's name, color or whether it shows separately. Permissions can't be changed here.",
      {"role": ROLE, "name": text("New name"), "color": text("Hex code like #ff8800"),
       "show_separately": flag("Show its members separately in the member list")},
      required=["role"], perms=["manage_roles"])
async def edit_role(ctx: Context, role, name=None, color=None, show_separately=None):
    r = ctx.role(role)
    ctx.check_can_manage(r)
    changes, old = {}, r.name
    if name:
        changes["name"] = name[:100]
    if color:
        changes["colour"] = parse_color(color)
    if show_separately is not None:
        changes["hoist"] = show_separately
    if not changes:
        raise ToolError("what should change about it?")
    ctx.undo = ("edit_role", {"role": str(r.id), "name": old if name else None,
                              "color": str(r.colour) if color else None,
                              "show_separately": r.hoist if show_separately is not None else None})
    await r.edit(**changes, reason=ctx.reason("edit role"))
    return f"updated the {safe(old)} role" + (f", now called {safe(name[:100])}" if name else "")


@tool("Delete a role forever.", {"role": ROLE}, required=["role"], perms=["manage_roles"])
async def delete_role(ctx: Context, role):
    r = ctx.role(role)
    if r.managed:
        raise ToolError(f"{r.name} belongs to a bot or integration, it can't be deleted")
    ctx.check_can_manage(r)
    await ctx.confirm(f"delete the **{safe(r.name)}** role? {len(r.members)} members have it. can't be undone")
    await r.delete(reason=ctx.reason("delete role"))
    return f"deleted the {safe(r.name)} role"


# ── Undo ─────────────────────────────────────────────────────────────────────

@tool("Undo everything the person's previous command did, when they say undo or take that back. "
      "Kicks, sent messages and deleted things can't be undone.", changes=False)
async def undo_last(ctx: Context):
    batch = ctx.store.last_batch(ctx.guild.id, ctx.author.id)
    if not batch:
        raise ToolError("there's nothing to undo")
    if batch[0]["batch"] == ctx.message.id:
        raise ToolError("undo has to be its own message")
    results = []
    ctx.undoing = True
    try:
        for action in batch:
            if not action["undo"]:
                results.append(f"can't be undone: {action['summary']}")
                continue
            # Goes through every normal check, as the person asking.
            result = await ctx.runner.call(*json.loads(action["undo"]))
            if not result.startswith("ERROR"):
                ctx.store.mark_undone(action["id"])
            results.append(result)
    finally:
        ctx.undoing = False
    return "\n".join(results)


# ── Yahoo's own settings ─────────────────────────────────────────────────────

@tool("Show Yahoo's settings for this server.", changes=False)
async def show_settings(ctx: Context):
    def roles(key):
        found = map(ctx.guild.get_role, ctx.store.get(ctx.guild.id, key, []))
        return ", ".join(r.name for r in found if r) or "none"
    def channels(key):
        found = map(ctx.guild.get_channel_or_thread, ctx.store.get(ctx.guild.id, key, []))
        return ", ".join(c.name for c in found if c) or "none"
    log_channel = ctx.guild.get_channel(ctx.store.get(ctx.guild.id, "log_channel") or 0)
    welcome_in = ctx.guild.get_channel((ctx.store.get(ctx.guild.id, "welcome") or {}).get("channel", 0))
    on = ctx.store.get(ctx.guild.id, "automod", {})
    return (f"Trusted mod roles: {roles('trusted_roles')}\nRank ladder, lowest first: {roles('rank_ladder')}\n"
            f"Log channel: {log_channel.name if log_channel else 'none'}\n"
            f"Replies to everything in: {channels('always_on')}\n"
            f"Welcome messages: {f'in {welcome_in.name}' if welcome_in else 'off'}\n"
            f"Roles for new members: {roles('auto_roles')}\nTimezone: {ctx.store.get(ctx.guild.id, 'timezone', 'not set')}\n"
            f"Automatic moderation: {', '.join(name for key, name in RULES.items() if on.get(key)) or 'off'}\n"
            f"Not checked by it: {channels('automod_ignored')}\nWarning steps: {steps_text(warning_steps(ctx))}")


def check_runs_server(ctx: Context):
    """Automatic moderation affects everyone, so being Yahoo's owner isn't enough."""
    if not ctx.author.guild_permissions.manage_guild:
        raise ToolError("the person asking doesn't have the 'manage server' permission here")


@tool("Turn automatic moderation on or off: deletes spam, scam links or invites to other servers, warns about "
      "raids, mutes people who collect warnings.",
      {"rule": choice("Which part. Use all if they didn't say", "all", *RULES), "on": flag("True or false")},
      required=["rule", "on"], perms=["manage_messages", "moderate_members"], owner_only=True)
async def set_automod(ctx: Context, rule, on):
    check_runs_server(ctx)
    chosen = list(RULES) if rule == "all" else [rule]
    ctx.undo = None
    ctx.store.set(ctx.guild.id, "automod",
                  {**ctx.store.get(ctx.guild.id, "automod", {}), **{r: on for r in chosen}})
    return f"turned {'on' if on else 'off'} {', '.join(RULES[r] for r in chosen)}"


@tool("Stop automatic moderation from checking a channel, or check it again.",
      {"ignored": flag("True to leave the channel alone")}, required=["ignored"], in_channel=True, owner_only=True)
async def ignore_channel(ctx: Context, channel, ignored):
    check_runs_server(ctx)
    ids = [i for i in ctx.store.get(ctx.guild.id, "automod_ignored", []) if i != channel.id]
    ctx.store.set(ctx.guild.id, "automod_ignored", ids + [channel.id] if ignored else ids)
    return f"automatic moderation {'leaves' if ignored else 'checks'} {channel.mention}{' alone' if ignored else ' again'}"


@tool("Choose how long someone is muted when they reach a number of warnings. Turns those mutes on.",
      {"warnings": number("How many warnings"), "mute_minutes": number("Minutes muted, 0 removes this step")},
      required=["warnings", "mute_minutes"], perms=["moderate_members"], owner_only=True)
async def set_warning_step(ctx: Context, warnings, mute_minutes):
    check_runs_server(ctx)
    if not 1 <= warnings <= 50 or not 0 <= mute_minutes <= 28 * 1440:
        raise ToolError("use 1 to 50 warnings and a mute of up to 28 days")
    steps = dict(warning_steps(ctx))
    steps.pop(warnings, None)
    if mute_minutes:
        steps[warnings] = mute_minutes
    if not steps:
        raise ToolError("that's the last step. Turn off the warnings rule instead")
    ctx.store.set(ctx.guild.id, "warning_steps", steps)
    ctx.store.set(ctx.guild.id, "automod", {**ctx.store.get(ctx.guild.id, "automod", {}), "warnings": True})
    return f"set the warning steps: {steps_text(steps)}"


@tool("Pause all invites so nobody new can join, for example during a raid. Or let people join again.",
      {"on": flag("True to pause, false to let people join again"),
       "minutes": number("How long to pause, up to 1440. Default 60.")},
      required=["on"], perms=["manage_guild"])
async def pause_invites(ctx: Context, on, minutes=60):
    if minutes > 1440:
        raise ToolError("Discord only allows pausing invites for up to a day")
    until = discord.utils.utcnow() + datetime.timedelta(minutes=minutes) if on else None
    await ctx.guild.edit(invites_disabled_until=until, reason=ctx.reason("invites"))
    ctx.undo = ("pause_invites", {"on": not on})
    return f"paused invites for {minutes_text(minutes)}" if on else "let people join again"


@tool("Let everyone with a role give Yahoo commands, or stop trusting that role.",
      {"role": ROLE, "trusted": flag("True to trust, false to stop")}, required=["role", "trusted"], owner_only=True)
async def trust_role(ctx: Context, role, trusted):
    r = ctx.role(role)
    ids = [i for i in ctx.store.get(ctx.guild.id, "trusted_roles", []) if i != r.id]
    if trusted:
        await ctx.confirm(f"let everyone with **{safe(r.name)}** ({len(r.members)} people) give me commands? "
                          "they still need the matching Discord permissions")
        ids.append(r.id)
    ctx.store.set(ctx.guild.id, "trusted_roles", ids)
    return f"{'now taking' if trusted else 'no longer taking'} commands from {safe(r.name)}"


@tool("Set the rank ladder used to promote and demote people.",
      {"roles": text("Role names separated by commas, lowest rank first")}, required=["roles"], owner_only=True)
async def set_rank_ladder(ctx: Context, roles):
    ladder = [ctx.role(name) for name in roles.split(",") if name.strip()]
    if len(set(ladder)) < len(ladder) or not ladder:
        raise ToolError("list each rank once, lowest first")
    ctx.store.set(ctx.guild.id, "rank_ladder", [r.id for r in ladder])
    return "set the ranks to " + " < ".join(safe(r.name) for r in ladder)


def check_stays(channel):
    if isinstance(channel, discord.Thread):
        raise ToolError("that's a thread, and those close when they go quiet. Pick a normal channel")


@tool("Choose the channel where every action gets logged, or turn logging there off.",
      {"on": flag("False to turn it off")}, perms=["view_channel", "send_messages"], in_channel=True, owner_only=True)
async def set_log_channel(ctx: Context, channel, on=True):
    if on:
        check_stays(channel)
    ctx.store.set(ctx.guild.id, "log_channel", channel.id if on else None)
    return f"logging to {channel.mention}" if on else "turned off the log channel"


@tool("Make Yahoo reply to every message in a channel without being called, or stop that.",
      {"on": flag("True or false")}, required=["on"], in_channel=True, owner_only=True)
async def set_always_on(ctx: Context, channel, on):
    check_writable(channel)
    ids = [i for i in ctx.store.get(ctx.guild.id, "always_on", []) if i != channel.id]
    ctx.store.set(ctx.guild.id, "always_on", ids + [channel.id] if on else ids)
    return f"{'replying to everything' if on else 'only replying when called'} in {channel.mention}"


@tool("Forget the remembered conversation of a channel.", perms=["manage_messages"], in_channel=True)
async def forget_chat(ctx: Context, channel):
    ctx.store.forget(f"ch_{channel.id}")
    return f"forgot our chat in {channel.mention}"
