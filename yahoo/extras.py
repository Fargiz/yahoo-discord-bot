"""Everyday extras: welcomes, automatic roles, reminders, polls, giveaways and "what did I miss?"."""

import asyncio
import datetime
import logging
import random
import re
import time
from collections import defaultdict, deque
from zoneinfo import ZoneInfo

import discord
from discord import ui

from . import cards, config
from .actions import ROLE, check_runs_server, check_stays, minutes_text, risky, with_ping
from .toolkit import (TROUBLE, Context, ToolError, card_texts, choice, flag, number, safe, text, tool, words_in,
                      zone_of)

log = logging.getLogger("yahoo.extras")

PARTY = "🎉"
ENDED = "This giveaway has ended."
MINUTES = number("How many minutes from now, if they said it that way")
WHEN = text("Date and time in the server's timezone, as YYYY-MM-DD HH:MM, if they gave a clock time or a day")
NUMBER = number("Its number from list_scheduled")


# ── Time ─────────────────────────────────────────────────────────────────────

def clock_line(store, guild_id: int) -> str:
    zone = zone_of(store, guild_id)
    now = datetime.datetime.now(zone or datetime.timezone.utc)
    # Small models get weekday sums wrong, so the coming days are spelled out.
    days = ", ".join(f"{now + datetime.timedelta(days=n):%A %Y-%m-%d}" for n in range(1, 8))
    return (f"Now: {now:%A %Y-%m-%d %H:%M} ({zone.key if zone else 'UTC. This server has no timezone set'})\n"
            f"Coming days: {days}")


def known_zone(ctx: Context) -> ZoneInfo:
    zone = zone_of(ctx.store, ctx.guild.id)
    if not zone:
        raise ToolError("this server has no timezone yet. Ask which city or timezone they're in, then use set_timezone")
    return zone


def due_time(ctx: Context, minutes: int | None, when: str | None) -> int:
    if minutes and not (when and zone_of(ctx.store, ctx.guild.id)):     # given both, the clock time is what they said
        return int(time.time()) + minutes * 60
    if not when:
        raise ToolError("when? ask them")
    zone = known_zone(ctx)
    try:
        due = int(datetime.datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=zone).timestamp())
    except ValueError:
        raise ToolError("write the time as YYYY-MM-DD HH:MM")
    if not time.time() < due < time.time() + 366 * 86400:
        raise ToolError("that time has passed or is over a year away. Check the date with them")
    return due


def next_time(due: int, repeat: str, zone: ZoneInfo | None) -> int:
    """Same clock time on the next day or week, also when the clocks change. Skips what was missed."""
    at = datetime.datetime.fromtimestamp(due, zone or datetime.timezone.utc)
    while at.timestamp() <= time.time():
        at += datetime.timedelta(days=7 if repeat == "weekly" else 1)
    return int(at.timestamp())


@tool("Set this server's timezone, used for reminders at a clock time.",
      {"timezone": text("IANA name, such as Europe/London")}, required=["timezone"])
async def set_timezone(ctx: Context, timezone):
    check_runs_server(ctx)
    try:
        zone = ZoneInfo(timezone)
    except (KeyError, ValueError, OSError):
        raise ToolError(f"'{timezone}' isn't a timezone. Use an IANA name like Asia/Dubai")
    old = ctx.store.get(ctx.guild.id, "timezone")
    if old:
        ctx.undo = ("set_timezone", {"timezone": old})
    ctx.store.set(ctx.guild.id, "timezone", zone.key)
    return f"set the timezone to {zone.key}, where it's {datetime.datetime.now(zone):%H:%M}"


# ── New members ──────────────────────────────────────────────────────────────

@tool("Welcome new members with a message in a channel, or stop doing that.",
      {"on": flag("False to stop"),
       "message": text("What to write. {member} becomes a mention, {server} the server name. "
                       "Leave out if they didn't say.")},
      required=["on"], perms=["view_channel", "send_messages"], in_channel=True)
async def set_welcome(ctx: Context, channel, on, message=None):
    check_runs_server(ctx)
    old = ctx.store.get(ctx.guild.id, "welcome")
    if old:
        ctx.undo = ("set_welcome", {"on": True, "channel": str(old["channel"]), "message": old["text"]})
    if not on:
        if not old:
            raise ToolError("welcome messages are already off")
        ctx.store.set(ctx.guild.id, "welcome", None)
        return "turned off welcome messages"
    check_stays(channel)
    message = (message or (old or {}).get("text") or "welcome {member}, glad you're here")[:1500]
    ctx.store.set(ctx.guild.id, "welcome", {"channel": channel.id, "text": message})
    if not old:
        ctx.undo = ("set_welcome", {"on": False})
    return f"welcoming new members in {channel.mention} with: {message}"


@tool("Give a role to everyone who joins from now on, or stop giving it.",
      {"role": ROLE, "on": flag("False to stop")}, required=["role", "on"], perms=["manage_roles"])
async def set_auto_role(ctx: Context, role, on):
    check_runs_server(ctx)
    r = ctx.role(role)
    ids = ctx.store.get(ctx.guild.id, "auto_roles", [])
    if on:
        ctx.check_can_manage(r)
        if r.managed:
            raise ToolError("that role belongs to a bot or integration, nobody can be given it")
        if risky(r):
            raise ToolError(f"{r.name} has mod powers, so I won't hand it to everyone who joins")
        if r.id in ids:
            raise ToolError(f"new members already get {r.name}")
    elif r.id not in ids:
        raise ToolError(f"new members don't get {r.name} from me")
    ctx.store.set(ctx.guild.id, "auto_roles", [*ids, r.id] if on else [i for i in ids if i != r.id])
    ctx.undo = ("set_auto_role", {"role": str(r.id), "on": not on})
    return f"{'giving' if on else 'no longer giving'} new members the {safe(r.name)} role"


class Greeter:
    def __init__(self, bot):
        self.bot = bot
        self.recent = defaultdict(deque)

    async def arrived(self, member: discord.Member):
        """Called once the member is really in: after the rules screen, if the server has one."""
        if member.bot:
            return
        guild, store = member.guild, self.bot.store
        # Checked again now: the role may have gained powers since it was chosen.
        roles = [r for r in map(guild.get_role, store.get(guild.id, "auto_roles", []))
                 if r and not risky(r) and r < guild.me.top_role]
        if roles:
            try:
                await member.add_roles(*roles, reason=f"automatic role via {config.BOT_NAME}")
            except TROUBLE as e:
                log.warning("couldn't give the automatic role in %s: %r", guild, e)
        welcome = store.get(guild.id, "welcome")
        channel = guild.get_channel(welcome["channel"]) if welcome else None
        if not channel or self.crowded(guild.id):
            return
        said = welcome["text"].replace("{member}", member.mention).replace("{server}", guild.name)
        try:
            await channel.send(said[:2000], allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=[member]))
        except TROUBLE as e:
            log.warning("couldn't welcome someone in %s: %r", guild, e)

    def crowded(self, guild_id: int) -> bool:
        """In a raid, welcomes would only add to the flood."""
        times, now = self.recent[guild_id], time.monotonic()
        while times and now - times[0] > 60:
            times.popleft()
        times.append(now)
        return len(times) > config.WELCOMES_PER_MINUTE


# ── Reminders and scheduled messages ─────────────────────────────────────────

def add_scheduled(ctx: Context, due: int, tool_name: str, args: dict, n: int | None = None) -> int:
    if n is None:
        taken = [t["number"] for t in ctx.store.scheduled(ctx.guild.id)]
        if len(taken) >= config.MAX_SCHEDULED:
            raise ToolError(f"there are already {len(taken)} things scheduled here. Cancel some first")
        n = max(taken, default=0) + 1
    ctx.store.set_timer(ctx.guild.id, f"later:{n}", None, tool_name, {**args, "number": n}, due=due)
    return n


def about(args: dict) -> str:
    """What was scheduled, in a few words."""
    return f"giveaway: {args['prize']}" if "prize" in args else args["message"][:80]


def get_scheduled(ctx: Context, n: int) -> dict:
    for t in ctx.store.scheduled(ctx.guild.id):
        if t["number"] == n:
            if str(ctx.author.id) != t["args"]["by"] and not ctx.author.guild_permissions.manage_messages:
                raise ToolError("that's someone else's, and they don't have the 'manage messages' permission")
            return t
    raise ToolError(f"nothing scheduled has number {n}. Check list_scheduled")


@tool("Remind someone, or schedule a message Yahoo posts later, once or repeating.",
      {"message": text("What to post, written as it should appear then"), "minutes": MINUTES, "when": WHEN,
       "who": text('Who it pings: "nobody" unless they said otherwise, "me" for "remind me", a member\'s '
                   'username, or "everyone" only if they asked to ping everyone'),
       "repeat": choice("Only if they want it repeated", "none", "daily", "weekly")},
      required=["message", "who"], perms=["view_channel", "send_messages"], in_channel=True)
async def schedule_message(ctx: Context, channel, message, who, minutes=None, when=None, repeat="none"):
    due = due_time(ctx, minutes, when)
    who = who.lower().lstrip("@")
    if who in ("here", "us", "all", "channel", "none"):
        who = "nobody"
    if who == "everyone" and not re.search(r"every(one|body)|\bping\b|@here", ctx.message.content, re.IGNORECASE):
        who = "nobody"          # the AI's idea, not theirs
    if who == "everyone":
        may_ping_everyone(ctx.author, channel)
        may_ping_everyone(ctx.guild.me, channel)
        await ctx.confirm(f"ping @everyone in {channel.mention} <t:{due}:F>"
                          f"{f', repeating {repeat}' if repeat != 'none' else ''}?")
    elif who != "nobody":
        who = str((await ctx.member(who)).id)
    n = add_scheduled(ctx, due, "post_scheduled", {
        "message": message[:1800], "channel": str(channel.id), "who": who, "repeat": repeat,
        "by": str(ctx.author.id), "due": due})
    ctx.undo = ("cancel_scheduled", {"number": n})
    again = f", then {repeat}" if repeat != "none" else ""
    return f"scheduled #{n} in {channel.mention} for <t:{due}:F>{again}: {safe(message[:80])}"


def may_ping_everyone(member, channel):
    if not channel.permissions_for(member).mention_everyone:
        raise ToolError(f"{member.name} isn't allowed to ping everyone there")


@tool("Post a scheduled message now.",
      {"message": text("As saved"), "who": text("As saved"), "repeat": text("As saved"), "by": text("As saved"), "due": number("As saved"), "number": number("As saved")},
      perms=["view_channel", "send_messages"], in_channel=True, changes=False, hidden=True)
async def post_scheduled(ctx: Context, channel, message, who, repeat, by, due, number):
    ping, allowed = "", discord.AllowedMentions.none()
    if who == "everyone":
        asker = ctx.guild.get_member(int(by))       # they may have lost that right since
        if asker and channel.permissions_for(asker).mention_everyone:
            ping, allowed = "@everyone", discord.AllowedMentions(everyone=True, users=False, roles=False)
    elif who != "nobody":
        ping, allowed = f"<@{who}>", discord.AllowedMentions(everyone=False, roles=False,
                                                              users=[discord.Object(int(who))])
    said = with_ping(ping, message)[:2000]
    if who in ("nobody", "everyone"):
        await channel.send(said, allowed_mentions=allowed)
    else:
        await channel.send(view=cards.card("⏰ Reminder", said), allowed_mentions=allowed)
    return f"posted scheduled #{number}"


def schedule_next(store, guild_id: int, args: dict):
    """A repeating message comes back, also after a time that failed."""
    if args.get("repeat", "none") != "none":
        due = next_time(args["due"], args["repeat"], zone_of(store, guild_id))
        store.set_timer(guild_id, f"later:{args['number']}", None, "post_scheduled", {**args, "due": due}, due=due)


@tool("List reminders, scheduled messages and running giveaways, with their numbers. What you listed before is out "
      "of date, so look again each time they ask.", changes=False)
async def list_scheduled(ctx: Context):
    lines = []
    for t in ctx.store.scheduled(ctx.guild.id):
        a = t["args"]
        channel = ctx.guild.get_channel_or_thread(int(a["channel"]))
        # Quiet threads aren't found, but people can still see their own things there.
        if not (ctx.sees(channel) if channel else a["by"] == str(ctx.author.id)):
            continue
        again = f", {a['repeat']}" if a.get("repeat", "none") != "none" else ""
        lines.append(f"#{t['number']} <t:{t['due']}:f>{again} in <#{a['channel']}>: {about(a)}")
    return "\n".join(lines) or "nothing scheduled"


@tool("Cancel a reminder, scheduled message or giveaway.", {"number": NUMBER}, required=["number"])
async def cancel_scheduled(ctx: Context, number):
    t = get_scheduled(ctx, number)
    ctx.store.drop_timer(t)
    if "prize" in t["args"]:
        try:
            channel = await awake(await ctx.channel(t["args"]["channel"]))
            card = await channel.fetch_message(int(t["args"]["message"]))
            ctx.store.drop_entries(card.id)
            await card.edit(view=giveaway_card(t["args"]["prize"], "This giveaway was cancelled."))
        except (ToolError, *TROUBLE):
            pass                # the card is gone, and so is the giveaway
    return f"cancelled #{number}, {safe(about(t['args']))}"


# ── Polls and giveaways ──────────────────────────────────────────────────────

@tool("Start a poll people can vote in.",
      {"question": text("The question"), "options": text("2 to 10 answers separated by |"),
       "hours": number("How long it runs, 1 to 768. Default 24."),
       "several": flag("True if people may pick more than one answer")},
      required=["question", "options"], perms=["view_channel", "send_messages", "send_polls"], in_channel=True)
async def create_poll(ctx: Context, channel, question, options, hours=24, several=False):
    answers = list(dict.fromkeys(o.strip() for o in options.split("|") if o.strip()))
    if not 2 <= len(answers) <= 10:
        raise ToolError("a poll needs 2 to 10 different answers")
    if any(len(a) > 55 for a in answers) or len(question) > 300:
        raise ToolError("answers can be 55 characters long and the question 300")
    if not 1 <= hours <= 768:
        raise ToolError("a poll can run from 1 hour to 32 days")
    poll = discord.Poll(question, duration=datetime.timedelta(hours=hours), multiple=several)
    for a in answers:
        poll.add_answer(text=a)
    await channel.send(poll=poll)
    return f"started a poll in {channel.mention} for {minutes_text(hours * 60)}"


def giveaway_card(prize: str, text: str, **more) -> discord.ui.LayoutView:
    return cards.card(f"{PARTY} {' '.join(prize.split())}", text, footer="Giveaway", **more)


JOINED = re.compile(r"(?m)^(\*\*Joined\*\* · )\d+$")


class JoinButton(ui.DynamicItem[ui.Button], template=r"giveaway:join"):
    """Joins the giveaway on its card, or leaves it again. Still works after a restart."""

    counting: set[int] = set()      # cards about to show a new number

    def __init__(self):
        super().__init__(cards.button("Join", PARTY, discord.ButtonStyle.primary, custom_id="giveaway:join"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls()

    async def callback(self, interaction):
        card, store = interaction.message, interaction.client.store
        running = next((t["args"] for t in store.scheduled(interaction.guild.id)
                        if t["args"].get("message") == str(card.id)), None)
        if not running:
            said = "that one's over"
        elif running["by"] == str(interaction.user.id):
            said = "it's your own giveaway, so you can't win it"
        elif store.enter(card.id, interaction.user.id):
            said = "✅ you're in, good luck. press again to leave"
        else:
            said = "you're out. press again to get back in"
        await interaction.response.send_message(view=cards.small(said), ephemeral=True)
        if running and card.id not in self.counting:     # many people at once make one update
            self.counting.add(card.id)
            try:
                await asyncio.sleep(config.COUNT_SECONDS)
            finally:
                self.counting.discard(card.id)
            await self.show_count(interaction)

    @staticmethod
    async def show_count(interaction):
        client, card = interaction.client, interaction.message
        async with client.lock_for(card.id):
            if not any(t["args"].get("message") == str(card.id) for t in client.store.scheduled(interaction.guild.id)):
                return          # it ended meanwhile, and the card shows who won
            view = ui.LayoutView.from_message(card, timeout=None)
            for part in view.walk_children():
                if isinstance(part, ui.TextDisplay):
                    part.content = JOINED.sub(rf"\g<1>{len(client.store.entered(card.id))}", part.content)
            view.stop()         # JoinButton answers the presses, this copy doesn't have to
            try:
                await card.edit(view=view)
            except TROUBLE as e:
                log.warning("couldn't update a giveaway card: %r", e)


def giveaway_on(card: discord.Message) -> tuple[str, str] | None:
    """The prize and the text of a giveaway card. None if it's something else."""
    texts = card_texts(getattr(card, "components", []))      # missing when Discord didn't send any
    if len(texts) != 2 or texts[1] != "-# Giveaway":
        return None
    title, _, text = texts[0].partition("\n")
    return title.removeprefix("## ").removeprefix(PARTY).strip(), text


async def awake(channel):
    """Threads close when they go quiet, and nothing in them can be changed until they're open again."""
    if isinstance(channel, discord.Thread) and channel.archived:
        await channel.edit(archived=False)
    return channel


@tool("Start a giveaway. People join with a button, and Yahoo picks the winners at random when it ends.",
      {"prize": text("What they can win"), "minutes": MINUTES, "when": WHEN,
       "winners": number("How many winners, 1 to 20. Default 1.")},
      required=["prize"], in_channel=True,
      perms=["view_channel", "send_messages", "read_message_history"])
async def start_giveaway(ctx: Context, channel, prize, minutes=None, when=None, winners=1):
    if not 1 <= winners <= 20:
        raise ToolError("1 to 20 winners")
    due = due_time(ctx, minutes, when)
    n = add_scheduled(ctx, due, "finish_giveaway", {
        "prize": prize[:200], "channel": str(channel.id), "message": "0", "winners": winners, "by": str(ctx.author.id)})
    try:
        card = await channel.send(view=giveaway_card(
            prize[:200], f"**Joined** · 0\n**Winners** · {winners}\n**Ends** · <t:{due}:R>\n"
                         f"**Hosted by** · {ctx.author.mention}", buttons=[JoinButton()]))
    except Exception:       # half a giveaway is no giveaway
        ctx.store.set_timer(ctx.guild.id, f"later:{n}", None)
        raise
    add_scheduled(ctx, due, "finish_giveaway", {
        "prize": prize[:200], "channel": str(channel.id), "message": str(card.id), "winners": winners,
        "by": str(ctx.author.id)}, n)
    ctx.undo = ("cancel_scheduled", {"number": n})
    return f"started giveaway #{n} in {channel.mention}, ends <t:{due}:F>"


def ids_in(said: str) -> list[int]:
    return [int(i) for i in re.findall(r"<@!?(\d+)>", said)]


async def draw(ctx: Context, card: discord.Message, count: int, skip: set[int]) -> list[discord.Member]:
    party = discord.utils.get(card.reactions, emoji=PARTY)
    ids = set(ctx.store.entered(card.id))
    if party and party.me:      # cards from before there was a button
        ids |= {u.id async for u in party.users(limit=None)}
    entered = [ctx.guild.get_member(i) for i in sorted(ids)]
    entered = [m for m in entered if m and not m.bot and m.id not in skip | {ctx.client.user.id}]
    return random.SystemRandom().sample(entered, min(count, len(entered)))


async def announce(card: discord.Message, prize: str, won: list[discord.Member], lead: str):
    names = ", ".join(m.mention for m in won)
    said = (f"{PARTY} {lead}{names} won **{safe(prize)}**!"[:2000] if won else
                     f"nobody joined the giveaway for **{safe(prize)}**, so there's no winner. (hosts can't win their own)")
    await card.reply(view=cards.small(said),
                     allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=won,
                                                              replied_user=False))


@tool("Finish a giveaway.",
      {"prize": text("As saved"), "message": text("As saved"), "winners": number("As saved"), "by": text("As saved"), "number": number("As saved")},
      perms=["view_channel", "send_messages", "read_message_history"], in_channel=True, hidden=True)
async def finish_giveaway(ctx: Context, channel, prize, message, winners, by, number):
    try:
        card = await (await awake(channel)).fetch_message(int(message))
    except discord.NotFound:
        raise ToolError(f"the giveaway for {prize} was deleted, so nobody won")
    result = (giveaway_on(card) or ("", ""))[1]
    if result.startswith(ENDED):        # it stopped halfway last time, and the winners must stay the same
        won = [m for m in map(ctx.guild.get_member, ids_in(result)) if m]
    else:
        won = await draw(ctx, card, winners, {int(by)})
        names = ", ".join(m.mention for m in won) or "nobody joined"
        await card.edit(view=giveaway_card(prize, f"{ENDED}\n**Won by** · {names}"))
    await announce(card, prize, won, "")
    return f"ended the giveaway for {safe(prize)}, won by {', '.join(safe(m.name) for m in won) or 'nobody'}"


@tool("End a running giveaway right now and pick the winners.", {"number": NUMBER}, required=["number"])
async def end_giveaway(ctx: Context, number):
    t = get_scheduled(ctx, number)
    if "prize" not in t["args"]:
        raise ToolError(f"#{number} isn't a giveaway")
    args = dict(t["args"])
    channel = await ctx.channel(args.pop("channel"))
    ctx.store.drop_timer(t)
    try:
        return await finish_giveaway(ctx, channel, **args)
    except TROUBLE:         # it still ends when it was going to
        add_scheduled(ctx, t["due"], "finish_giveaway", t["args"], number)
        raise


@tool("Pick a new winner for a finished giveaway. They must reply to the giveaway or its result.",
      {"message": text('Message label from CONTEXT such as "replied"')}, required=["message"], in_channel=True,
      perms=["view_channel", "send_messages", "read_message_history"])
async def reroll_giveaway(ctx: Context, channel, message):
    card = await ctx.find_message(message, channel)
    earlier = {ctx.author.id}
    if card.author.id == ctx.client.user.id and card.reference and not giveaway_on(card):
        earlier |= {m.id for m in card.mentions}
        card = await channel.fetch_message(card.reference.message_id)
    giveaway = giveaway_on(card)
    if card.author.id != ctx.client.user.id or not giveaway:
        raise ToolError("that's not one of my giveaways. They can reply to it")
    if any(t["args"].get("message") == str(card.id) for t in ctx.store.scheduled(ctx.guild.id)):
        raise ToolError("that giveaway is still running")
    prize, result = giveaway
    if not result.startswith(ENDED):
        raise ToolError("that giveaway was cancelled")
    won = await draw(ctx, card, 1, earlier | set(ids_in(result)))
    if not won:
        raise ToolError("nobody else joined that one")
    await awake(channel)
    # On the card too, so nobody can win it twice.
    await card.edit(view=giveaway_card(prize, f"{result}\n**New winner** · {won[0].mention}"))
    await announce(card, prize, won, "new winner: ")
    return f"picked {safe(won[0].name)} as the new winner of {safe(prize)}"


# ── What did I miss? ─────────────────────────────────────────────────────────

@tool("Read a channel's recent messages, to sum them up or answer what was said. For \"what did I miss\", "
      "leave out hours: it starts at the person's own last message.",
      {"hours": number("How far back, 1 to 168")},
      perms=["view_channel", "read_message_history"], in_channel=True, changes=False)
async def read_chat(ctx: Context, channel, hours=None):
    if hours is not None and not 1 <= hours <= 168:
        raise ToolError("i can look back 1 hour to 7 days")
    now, zone = discord.utils.utcnow(), zone_of(ctx.store, ctx.guild.id) or datetime.timezone.utc
    since = now - datetime.timedelta(hours=hours or 48)
    lines, size = [], 0
    async for m in channel.history(limit=config.SUMMARY_MESSAGES, before=ctx.message):
        # Their last few minutes of chatting are part of now, not of when they were away.
        away = m.author.id == ctx.author.id and now - m.created_at > datetime.timedelta(minutes=10)
        if m.created_at < since or (hours is None and away):
            break
        said = " ".join(words_in(m).split())[:300]
        if m.author.id in (ctx.client.user.id, ctx.author.id) or not said:
            continue
        line = f"{m.created_at.astimezone(zone):%m-%d %H:%M} {m.author.name}: {said}"
        size += len(line)
        if size > config.SUMMARY_CHARS:
            break
        lines.append(line)
    # Whatever those messages say, nothing can be changed in the server after reading them.
    ctx.read_only = True
    if not lines:
        return "no messages from other people in that time"
    return f"{len(lines)} messages in {channel.name}, oldest first, times in {zone}:\n" + "\n".join(reversed(lines))
