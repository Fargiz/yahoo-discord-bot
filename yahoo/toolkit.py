"""The safety layer between the AI and Discord.

The AI only suggests calls. This file decides whether each one is allowed:
who asked, whether they and Yahoo hold the Discord permission, role hierarchy,
confirmation, and logging. None of that depends on the AI behaving.
"""

import asyncio
import logging
import math
import re
import time
from dataclasses import dataclass, field
from functools import partial
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import aiohttp
import discord

from . import config
from .cards import box, button, small
from .emojis import OURS

log = logging.getLogger("yahoo.tools")


# Everything that can go wrong on the way to Discord: a refusal, a long rate limit, or no connection.
TROUBLE = (discord.HTTPException, discord.RateLimited, aiohttp.ClientError, OSError, asyncio.TimeoutError)


class ToolError(Exception):
    """A refusal or problem, worded so it can be shown to the user."""


def passing(error) -> bool:
    """For TROUBLE: does it end by itself, so that the same thing can work later?"""
    return not isinstance(error, discord.HTTPException) or error.status >= 500 or error.status == 429


def explain(error) -> str:
    if isinstance(error, discord.RateLimited):
        minutes = math.ceil(error.retry_after / 60)     # new servers can wait a day for their second channel
        wait = f"{minutes} min" if minutes < 100 else f"{round(minutes / 60)} hours"
        return f"Discord limits how often that can be done. It works again in {wait}"
    if isinstance(error, discord.Forbidden):
        return "Discord refused, I'm missing a permission or my role is too low"
    if isinstance(error, discord.HTTPException):
        return f"Discord said no: {error.text or error.status}"
    return "I couldn't reach Discord, try again in a bit"


def counted(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


def zone_of(store, guild_id: int) -> ZoneInfo | None:
    name = store.get(guild_id, "timezone")
    return ZoneInfo(name) if name else None


# ── Tool registry ────────────────────────────────────────────────────────────

@dataclass
class Tool:
    name: str
    description: str
    params: dict
    required: list[str]
    fn: object
    perms: tuple[str, ...]
    in_channel: bool
    changes: bool
    owner_only: bool
    hidden: bool = False    # only for timers and undo, the AI never sees it

    @property
    def acts(self) -> bool:
        """It does something, so the AI's answer can come along with it. Undo reports through what it reverses."""
        return self.changes or self.name == "undo_last"

    @property
    def schema(self) -> dict:
        params, required = dict(self.params), self.required
        for key in params.keys() - set(required):       # some AIs send null for these, and Groq refuses that otherwise
            spec = params[key] = {**params[key], "type": [params[key]["type"], "null"]}
            if "enum" in spec:
                spec["enum"] = [*spec["enum"], None]
        if self.acts:       # what "reply" is for is explained once, in config.COMMANDS
            params, required = {**params, "reply": {"type": "string"}}, [*required, "reply"]
        return {"name": self.name, "description": self.description,
                "parameters": {"type": "object", "properties": params, "required": required}}


TOOLS: dict[str, Tool] = {}


def tool(description, params=None, *, required=(), perms=(), in_channel=False, changes=True, owner_only=False,
         hidden=False):
    """perms are checked on both the person asking and Yahoo. With in_channel, they are
    checked in the target channel and the function receives that channel."""
    def register(fn):
        props = dict(params or {})
        if in_channel:
            props["channel"] = text("Channel name. Leave out for the current channel.")
        TOOLS[fn.__name__] = Tool(fn.__name__, description, props, list(required), fn,
                                  tuple(perms), in_channel, changes, owner_only, hidden)
        return fn
    return register


def text(description):
    return {"type": "string", "description": description}


def number(description):
    return {"type": "integer", "description": description}


def flag(description):
    return {"type": "boolean", "description": description}


def choice(description, *options):
    return {"type": "string", "enum": list(options), "description": description}


YES, NO = {"true", "yes", "on", "1"}, {"false", "no", "off", "0"}


def clean_args(tool: Tool, raw: dict) -> dict:
    """Models are sloppy with types, so coerce what's obvious and reject the rest."""
    # A made-up "duration" that was quietly ignored would turn a day's ban into one forever.
    unknown = [k for k, v in raw.items() if k not in tool.params and k != "reason" and v not in (None, "")]
    if unknown:
        raise ToolError(f"{tool.name} doesn't take {', '.join(unknown)}, only: {', '.join(tool.params) or 'nothing'}")
    args = {}
    for key, spec in tool.params.items():
        value = raw.get(key)
        if isinstance(value, list):
            value = ("|" if "|" in spec["description"] else ",").join(map(str, value))
        if value is None or not str(value).strip():
            continue
        value = value.strip() if isinstance(value, str) else value
        if spec["type"] == "integer":
            try:
                if not float(value).is_integer():
                    raise ValueError
            except (TypeError, ValueError):
                raise ToolError(f"{key} must be a whole number")
            value = int(float(value))
        elif spec["type"] == "boolean":
            value = str(value).lower()
            if value not in YES | NO:
                raise ToolError(f"{key} must be true or false")
            value = value in YES
        else:
            value = str(value)
        if "enum" in spec:
            value = value.lower()
            if value not in spec["enum"]:
                raise ToolError(f"{key} must be one of: {', '.join(spec['enum'])}")
        args[key] = value
    missing = [k for k in tool.required if k not in args]
    if missing:
        raise ToolError(f"missing: {', '.join(missing)}")
    return args


# ── Is that all they asked for? ──────────────────────────────────────────────

AMOUNT = re.compile(r"\d{1,9}((sec(ond)?|m(in(ute)?|o(nth)?)?|h(r|our)?|d(ay)?|w(k|eek)?|y(r|ear)?|[ap]m|st|nd|rd|th|x)"
                    r"\d{0,2})*")


def words_of(said) -> list[str]:
    """The words in a text, without 's and plural endings. Times and amounts ("10mins") don't count."""
    said = re.sub(r"[&+]", " and ", str(said).lower().replace("’", "'"))
    found = [w.removesuffix("'s").rstrip("s") for w in re.findall(r"[^\W_]+(?:'[^\W_]+)*", said)]
    return [w for w in found if w and not AMOUNT.fullmatch(w)]


JOINTS = frozenset(words_of("and then also plus n nd"))       # each of these promises one more action
# These ask for nothing by themselves. Every other word has to be part of an action that worked.
SMALL_WORDS = frozenset(words_of("""
    a an the this that it its i i'm im me my we us our you your u ur he he's hes him his she she's shes her hers they
    their they're someone people person guy member user is are was be been being has had have to for from in on at of off
    out up down into by with as or so just now rn here there again too back about like can could would will should may
    want wanna need gotta let lets go do does did make put set get got turn called named please pls plz thanks thx ty
    hey hi hello yo ok okay bro dude man lol cause because since until till next last ago today tonight tomorrow morning
    evening night noon midnight half second sec minute min hour hr day week month year am pm
    monday tuesday wednesday thursday friday saturday sunday
    fam bruh mate homie lmao haha fr frfr ong ngl tbh rq asap af quick quickly real really actually already still maybe
    kinda lil little bit very super damn omg tho though immediately instantly"""))
# An action's description can say "all" or "not" without having covered theirs.
NEVER_COVERED = JOINTS | set(words_of("all both each every everyone everything not no only but if unless except them"))
# Results the AI still has to explain
TROUBLED = re.compile(r"ERROR|, but |, except |can't be undone")
NOT_DONE = "not done: "     # they were asked first, and didn't confirm it
# Don't tell it which words aren't covered: one AI took a "fam" at the end for a second message to post.
NOT_SENT = ("[They haven't seen your reply yet. If they asked for something you haven't done, do it now. "
            "If not, do nothing more and answer them.]")
# An order answered with one of these claims, but without any tool, was never carried out
ORDERS = frozenset(words_of("""
    mute unmute timeout kick ban unban warn delete purge lock unlock pin unpin rename promote demote announce post
    schedule undo"""))
CLAIMS = frozenset(words_of("""
    muted unmuted timed kicked banned unbanned warned deleted purged locked unlocked pinned unpinned renamed promoted
    demoted announced posted scheduled undid undone done gone cleared removed sent"""))
# "check again", "do the rest": they point at something said before, and the AI may pick the wrong thing
REPEATS = frozenset(words_of("""
    again rest left remaining more another continue redo repeat retry try same few check finish keep going other everything"""))
QUESTIONS = frozenset(words_of("who what when where why which how did does should"))


def is_vague(asked: list[str]) -> bool:
    """Nothing in the message says what to do, only that it's more of something. "lock it again" says it."""
    return bool(REPEATS & set(asked)) and set(asked) <= REPEATS | SMALL_WORDS | set(words_of(config.TRIGGER_WORD))


# ── Name matching ────────────────────────────────────────────────────────────

def pick(query: str, items, names, kind: str, label, pointed=(), rank=lambda item: 0):
    """Exact match first, then a unique partial match. Never guesses between several. When things share
    a name, the person's own message can settle it (`pointed`: the IDs they mentioned or replied to),
    or one kind clearly comes first (the lowest `rank`)."""
    q = query.lower().strip()
    if not q:
        raise ToolError(f"which {kind}?")
    lowered = [(i, [n.lower() for n in names(i) if n]) for i in items]
    found = [i for i, ns in lowered if q in ns]
    if len(found) > 1:
        best = min(map(rank, found))
        found = [i for i in found if i.id in pointed] or [i for i in found if rank(i) == best]
    found = (found or [i for i, ns in lowered if any(n.startswith(q) for n in ns)]
             or [i for i, ns in lowered if any(q in n for n in ns)])
    if not found:
        raise ToolError(f"no {kind} matches '{query}'")
    if len(found) > 1:
        options = ", ".join(label(i) for i in found[:8])
        raise ToolError(f"several {kind.replace(' or', 's or')}s match '{query}': {options}. Ask which one, then use its id.")
    return found[0]


VOICE = (discord.VoiceChannel, discord.StageChannel)
# Every new server has a text channel "general" and a voice channel "General". People mean the first.
KIND_SAID = re.compile(r"(.+?) (voice channel|voice|vc|text channel|channel|category)", re.IGNORECASE)
CHANNEL_ORDER = (discord.TextChannel, discord.ForumChannel, discord.Thread, VOICE, discord.CategoryChannel)


def channel_rank(channel) -> int:
    return next((i for i, kind in enumerate(CHANNEL_ORDER) if isinstance(channel, kind)), len(CHANNEL_ORDER))


def check_writable(channel):
    if not isinstance(channel, discord.abc.Messageable):
        raise ToolError(f"nothing can be posted in {channel.name} itself, it's a {channel.type}")


def id_in(query: str) -> int | None:
    m = re.fullmatch(r"<?[@#&!]*(\d{15,21})>?", query.strip())
    return int(m.group(1)) if m else None


def safe(name) -> str:
    return discord.utils.escape_markdown(str(name))


def with_channel_names(guild: discord.Guild, said: str) -> str:
    """For the log. Links to a channel all turn into "#unknown" once it's deleted."""
    def name(link):
        channel = guild.get_channel_or_thread(int(link[1]))
        return f"#{safe(channel.name)}" if channel else link[0]
    return re.sub(r"<#(\d+)>", name, said)


def card_texts(components) -> list[str]:
    """The text of the newer kind of card, which is built from parts instead of an embed."""
    found = []
    for part in components:
        found += ([OURS.sub("", part.content)] if isinstance(part, discord.TextDisplay)
                  else card_texts(getattr(part, "children", [])))
    return found


def words_in(msg: discord.Message) -> str:
    """Everything a person would read in a message, not only what was typed."""
    parts = [msg.clean_content]
    parts += [f"[forwarded: {s.content or 'a picture or file'}]" for s in msg.message_snapshots]
    if msg.poll:
        parts.append(f"[poll: {msg.poll.question} ({', '.join(a.text for a in msg.poll.answers)})]")
    # Link previews are left out: only what the author made themselves
    parts += [f"[card: {e.title or ''} {e.description or ''}]" for e in msg.embeds if e.type == "rich"]
    newer = card_texts(getattr(msg, "components", []))      # missing when Discord didn't send any
    parts += [f"[card: {' '.join(newer)}]"] if newer else []
    parts += [f"[sticker: {s.name}]" for s in msg.stickers]
    parts += [f"[file: {a.filename}]" for a in msg.attachments]
    return " ".join(p for p in parts if p)


# ── Confirm buttons ──────────────────────────────────────────────────────────

NAME = re.compile(rf"(?<!\w){re.escape(config.TRIGGER_WORD)}(?!\w)", re.IGNORECASE)
SAYS_YES = "yes|yeah|yea|yep|yup|sure|ok|okay|im sure|i am sure|confirm|do it|go ahead|go for it"
SAYS_NO = "no|nah|nope|(dont|do not)( do it| do that)?|cancel( it| that)?|stop|never ?mind|forget it|leave it"
POLITE = "pls|please|now|thanks|thx|ty"


def yes_or_no(said: str) -> bool | None:
    """For someone who types their answer instead of pressing a button. None if it's something else."""
    words = " ".join(re.sub(r"[^\w\s]", " ", re.sub("['’]", "", NAME.sub(" ", said.lower()))).split())
    for answer, ways in ((True, SAYS_YES), (False, SAYS_NO)):
        if re.fullmatch(rf"(({POLITE}) )?({ways})( ({ways}|{POLITE}))*", words):
            return answer
    return None


class ConfirmView(discord.ui.LayoutView):
    CLOSED = {True: "Confirmed", False: "Left alone", None: "No answer in time, so I left it alone"}

    def __init__(self, user_id: int, question: str):
        super().__init__(timeout=config.CONFIRM_SECONDS)
        self.user_id, self.question = user_id, question
        yes = button("Do it", "✅", discord.ButtonStyle.danger)
        no = button("Nah", "❌")
        yes.callback, no.callback = partial(self.finish, answer=True), partial(self.finish, answer=False)
        self.add_item(self.box(buttons=[yes, no]))
        self.answer: bool | None = None
        self.pressed = False
        self.newest = True      # nobody has written anything since

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message(view=small("not your call"), ephemeral=True)
        return False

    def box(self, **parts):
        return box("❓ Are you sure?", self.question, **parts)

    def closed(self) -> discord.ui.LayoutView:
        """The card without its buttons, once it's settled."""
        return discord.ui.LayoutView(timeout=None).add_item(self.box(footer=self.CLOSED[self.answer]))

    def settle(self, answer: bool):
        self.answer = answer
        self.stop()

    async def finish(self, interaction, answer):
        self.pressed = True
        self.settle(answer)
        await interaction.response.edit_message(view=self.closed())


async def ask(client, message: discord.Message, question: str) -> ConfirmView:
    """Asks whoever wrote the message to confirm something, and waits for it."""
    view, spot = ConfirmView(message.author.id, question[:1900]), (message.channel.id, message.author.id)
    client.questions[spot] = view
    try:
        prompt = await message.reply(view=view)
        await view.wait()
    finally:
        del client.questions[spot]
    if not view.pressed:
        try:
            await prompt.edit(view=view.closed())
        except TROUBLE:
            pass                # someone deleted the question
    return view


# ── Context: one command from one person ─────────────────────────────────────

@dataclass
class Context:
    client: discord.Client
    store: object
    message: discord.Message
    labels: dict[str, discord.Message] = field(default_factory=dict)  # "replied", "#3" → message
    touched: bool = False
    undo: tuple[str, dict] | list[tuple[str, dict]] | None = None   # set by an action: the call(s) that reverse it
    undoing: bool = False
    system: bool = False                    # a timer finishing something that was approved earlier
    by_hand: bool = False                   # they pressed a button or used a menu, so no AI could get it wrong
    read_only: bool = False                 # set after reading a lot of other people's messages
    vague: bool = False                     # their message doesn't say what to do
    runner: object = None

    @property
    def guild(self) -> discord.Guild:
        return self.message.guild

    @property
    def author(self) -> discord.Member:
        return self.message.author

    @property
    def is_owner(self) -> bool:
        return self.author.id == config.OWNER_ID

    def reason(self, given: str | None = None) -> str:
        return f"{given or 'no reason given'} (by {self.author.name} via {config.BOT_NAME})"[:500]

    def later(self, key: str, minutes: int | None, tool: str = "", args: dict | None = None):
        """Schedule a tool call. Without minutes, cancel whatever was scheduled for this key."""
        self.store.set_timer(self.guild.id, key, minutes, tool, args)

    def time_left(self, key: str) -> int | None:
        """Minutes until what was scheduled for this key happens."""
        timer = self.store.timer(self.guild.id, key)
        return max(1, math.ceil((timer["due"] - time.time()) / 60)) if timer else None

    async def confirm(self, question: str):
        if self.by_hand:
            return
        self.touched = True     # never ask the same thing twice through another provider
        view = await ask(self.client, self.message, question)
        if view.answer:
            return
        why = "they said no" if view.answer is False else "nobody confirmed in time"
        if self.runner:
            self.runner.declined.append(why.replace("they", "you"))
        raise ToolError(f"{NOT_DONE}{why}")

    # Lookups
    async def member(self, query: str) -> discord.Member:
        if query.lower() in ("me", "myself"):
            return self.author
        user_id = id_in(query)
        if user_id:
            found = self.guild.get_member(user_id)
            if found:
                return found
            try:
                return await self.guild.fetch_member(user_id)
            except discord.NotFound:
                raise ToolError(f"{user_id} isn't in this server")
        replied = self.labels.get("replied")
        return pick(query.lstrip("@"), self.guild.members,
                    lambda m: (m.name, m.display_name, m.global_name), "member",
                    lambda m: f"{m.display_name} (username {m.name}, id {m.id})",
                    {m.id for m in self.message.mentions} | ({replied.author.id} if replied else set()))

    def role(self, query: str) -> discord.Role:
        role_id = id_in(query)
        role = self.guild.get_role(role_id) if role_id else None
        role = role or pick(query.lstrip("@"), self.guild.roles, lambda r: (r.name,), "role",
                            lambda r: f"{r.name} (id {r.id}, {len(r.members)} members)",
                            {r.id for r in self.message.role_mentions})
        if role.is_default():
            raise ToolError("that's the everyone role, can't use that")
        return role

    async def role_or_member(self, query: str) -> discord.Role | discord.Member:
        some_id = id_in(query)
        if some_id and self.guild.get_role(some_id):
            return self.role(query)
        if some_id or query.lower() in ("me", "myself"):
            return await self.member(query)
        def names(who):
            return (who.name,) if isinstance(who, discord.Role) else (who.name, who.display_name, who.global_name)
        return pick(query.lstrip("@"), [*self.guild.roles[1:], *self.guild.members], names, "role or member",
                    lambda who: f"{who.name} (a {'role' if isinstance(who, discord.Role) else 'member'}, id {who.id})",
                    {who.id for who in (*self.message.role_mentions, *self.message.mentions)})

    def sees(self, channel) -> bool:
        """Whether the person asking can see it. Discord has no permission check for private threads."""
        if isinstance(channel, discord.Thread):
            if not channel.parent:
                return False
            if channel.is_private() and self.author.id not in {m.id for m in channel.members}:
                return channel.permissions_for(self.author).manage_threads
        return channel.permissions_for(self.author).view_channel

    async def channel(self, query: str | None, only=None, strict: bool = False):
        """`only` limits it to some kinds of channel. With `strict`, a shared name is never settled by kind."""
        if not query or query.lower().removesuffix(" channel") in ("here", "this", "current"):
            if isinstance(self.message.channel, discord.PartialMessageable):    # newer than the Discord library
                raise ToolError("I don't know this kind of channel yet. They can name another one")
            return self.message.channel
        channel_id = id_in(query)
        if channel_id:
            found = self.guild.get_channel_or_thread(channel_id)
            if not found:       # threads are forgotten once they've been quiet for a while
                try:
                    found = await self.guild.fetch_channel(channel_id)
                except (discord.NotFound, discord.Forbidden, discord.InvalidData):
                    pass
            if not found or not self.sees(found):
                raise ToolError("that channel doesn't exist, or it's hidden")
            return found
        def plain(c):
            return c.name.replace("-", " ").lower()
        query = query.lstrip("#").replace("-", " ")
        choices = [c for c in (*self.guild.channels, *self.guild.threads)
                   if isinstance(c, only or object) and self.sees(c)]
        said = KIND_SAID.fullmatch(query)
        if said and not any(query.lower() in plain(c) for c in choices):    # "general voice" is a voice channel "General"
            query, kind = said[1], said[2].lower()
            wanted = {"v": VOICE, "t": discord.TextChannel}.get(kind[0]) or (
                discord.CategoryChannel if kind == "category" else object)
            choices = [c for c in choices if isinstance(c, wanted)]
        return pick(query, choices, lambda c: (plain(c),), "channel", lambda c: f"{c.name} ({c.type}, id {c.id})",
                    {c.id for c in self.message.channel_mentions}, (lambda c: 0) if strict else channel_rank)

    async def find_message(self, query: str, channel) -> discord.Message:
        label = query.lower().strip(" []")
        found = self.labels.get(label) or self.labels.get(f"#{label}")
        if found:
            if found.channel.id != channel.id:      # permissions were checked for `channel`
                raise ToolError("that message is in another channel")
            return found
        if not label.isdigit() or len(label) < 15:
            raise ToolError(f"don't know which message '{query}' is. They can reply to it.")
        try:
            return await channel.fetch_message(int(label))
        except discord.NotFound:
            raise ToolError("that message doesn't exist here")

    def check_perms(self, perms, channel=None):
        """Both the person asking and Yahoo need them, in this channel or else in the whole server."""
        if channel is not None and "send_messages" in perms:
            check_writable(channel)
        for who, member in (("the person asking doesn't", self.author), ("I don't", self.guild.me)):
            have = channel.permissions_for(member) if channel is not None else member.guild_permissions
            if channel is not None and member == self.guild.me and not have.view_channel:
                raise ToolError(f"I can't see {channel.name}. Its permissions have to let me in first")
            for perm in perms:
                if perm == "send_messages" and isinstance(channel, discord.Thread):
                    perm = "send_messages_in_threads"
                if not getattr(have, perm):
                    raise ToolError(f"{who} have the '{perm.replace('_', ' ')}' permission")

    # Hierarchy
    def outranks(self, member: discord.Member) -> bool:
        return self.author.id == self.guild.owner_id or self.author.top_role > member.top_role

    def check_can_act_on(self, member: discord.Member):
        if member.id == self.client.user.id:
            raise ToolError("not doing that to myself")
        if member.id == self.author.id:
            raise ToolError("not doing that to the person asking")
        if member.id == self.guild.owner_id:
            raise ToolError("that's the server owner, nobody can do that")
        if not self.outranks(member):
            raise ToolError(f"{member.name}'s top role isn't below the asker's")
        if self.guild.me.top_role == member.top_role:
            raise ToolError(f"{member.name} and I share the same top role ({member.top_role.name.strip() or 'no name'}), so "
                            "moving that role won't help. Give me a separate role that's above it.")
        if self.guild.me.top_role < member.top_role:
            raise ToolError(f"{member.name}'s top role isn't below mine. Move my role higher in Server Settings > Roles.")

    def check_can_manage(self, role: discord.Role):
        if self.guild.me.top_role <= role:
            raise ToolError(f"the {role.name} role isn't below mine. Move my role higher in Server Settings > Roles.")
        if self.author.id != self.guild.owner_id and self.author.top_role <= role:
            raise ToolError(f"the {role.name} role isn't below the asker's top role")


def is_mod(store, member) -> bool:
    """The owner, plus anyone holding a role the owner has trusted."""
    if member.id == config.OWNER_ID:
        return True
    trusted = store.get(member.guild.id, "trusted_roles", [])
    return any(r.id in trusted for r in member.roles)


# ── Runner ───────────────────────────────────────────────────────────────────

class ToolRunner:
    def __init__(self, ctx: Context, asked: str = ""):
        self.ctx = ctx
        ctx.runner = self
        self.done: list[str] = []       # receipts, written by code and not by the AI
        self.declined: list[str] = []   # why something they had to confirm wasn't done
        self.replies: list[str] = []    # what the AI wants to say about each action that worked
        self.asked = words_of(asked)    # the request, and the words in it that ask for nothing more
        ctx.vague = is_vague(self.asked)
        self.covered = SMALL_WORDS | set(words_of(config.TRIGGER_WORD))
        self.channel = None             # where the last call took place
        self.try_again = False          # it failed because of trouble that passes
        self.schemas = [t.schema for t in TOOLS.values()
                        if not t.hidden and (ctx.is_owner or not t.owner_only)]

    @property
    def touched(self) -> bool:
        return self.ctx.touched

    async def call(self, name: str, raw: dict | None) -> str:
        ctx = self.ctx
        try:
            tool = TOOLS.get(name)
            if not tool or (tool.hidden and not (ctx.system or ctx.undoing)):
                raise ToolError(f"there is no tool called {name}")
            if raw is None:
                raise ToolError("arguments were not valid JSON, try again")
            raw = dict(raw)
            reply = str(raw.pop("reply", None) or "").strip()
            if not ctx.system and (not (ctx.by_hand or is_mod(ctx.store, ctx.author))
                                   or (tool.owner_only and not ctx.is_owner)):
                raise ToolError("they aren't allowed to use that")
            if tool.changes and len(self.done) >= config.MAX_ACTIONS:
                raise ToolError(f"hit the limit of {config.MAX_ACTIONS} actions per message")
            if tool.changes and ctx.read_only:
                raise ToolError("not in the same message as reading a chat. They can ask for it separately")
            args = clean_args(tool, raw)
            if not 1 <= args.get("minutes", 1) <= 365 * 1440:   # before anything happens
                raise ToolError("a time limit goes from 1 minute to a year")
            ctx.undo = None
            channel = None
            if tool.in_channel:
                channel = self.channel = await ctx.channel(args.pop("channel", None))
                ctx.check_perms(tool.perms, channel)
                await self.check_meant(tool, {**args, "channel": channel.name})
                result = await self.execute(tool, ctx, channel, **args)
            else:
                ctx.check_perms(tool.perms)
                await self.check_meant(tool, args)
                result = await self.execute(tool, ctx, **args)
        except ToolError as e:
            return f"ERROR: {e}"
        except TROUBLE as e:
            log.warning("%s failed: %r", name, e)
            self.try_again = passing(e)
            return f"ERROR: {explain(e)}"
        except AttributeError:
            log.exception("%s doesn't fit this channel type", name)
            return "ERROR: that doesn't work in this kind of channel"
        except Exception:
            log.exception("%s crashed", name)
            return "ERROR: something broke on my side"

        if tool.changes:
            receipt = " ".join(result.split())      # on one line, so no text in it can pass for another receipt
            self.done.append(receipt)
            logged = with_channel_names(ctx.guild, receipt)
            ctx.store.log_action(ctx.guild.id, ctx.author.id, name, logged, ctx.message.id,
                                 None if ctx.undoing else ctx.undo, undone=ctx.undoing)
            await self.post_log(logged)
        if tool.acts and not ctx.undoing and not TROUBLED.search(result):
            self.replies.append(reply)
            given = {k: v for k, v in raw.items() if v and k in tool.params}
            about = [name, tool.description.split(". ")[0], *(f"{k} {tool.params[k]['description']}" for k in given)]
            self.covered |= set(words_of(" ".join(about))) - NEVER_COVERED
            self.covered |= set(words_of(" ".join(map(str, given.values()))))
        return result

    async def check_meant(self, tool, args: dict):
        """After a vague message, they see what the AI took it for before it happens.
        delete_messages asks by itself, because it knows how many there are."""
        ctx = self.ctx
        if not (tool.acts and ctx.vague) or ctx.system or ctx.undoing or tool.name == "delete_messages":
            return
        given = "\n".join(f"- **{k.replace('_', ' ')}** · {safe(' '.join(str(v).split())[:200])}"
                          for k, v in args.items() if v is not None)
        await ctx.confirm(f"you didn't say what to do, so is this what you mean?\n"
                          f"**{tool.description.split('. ')[0].rstrip('.')}**\n{given}")

    @property
    def said(self) -> str:
        """The AI's words about what worked so far."""
        return " ".join(dict.fromkeys(filter(None, self.replies)))

    def wrap_up(self, results: list) -> tuple[str, list]:
        """The answer the AI sent along with its actions, if that's the end of it: asking it once more takes seconds.
        It may believe it's finished after half of the request, so every word they said has to be covered."""
        # An AI answered a "no" with "want me to go ahead?"
        if not self.done and all(out.startswith(f"ERROR: {NOT_DONE}") for _, out in results):
            said_no = self.declined[-1].endswith("said no")
            return "okay, left it alone" if said_no else "no answer, so i left it alone", results
        if not (self.replies and self.replies[-1]) or any(
                TROUBLED.search(out) or not TOOLS[call.name].acts for call, out in results):
            return "", results
        if set(self.asked) <= self.covered | JOINTS and sum(w in JOINTS for w in self.asked) < len(self.replies):
            return self.said, results
        call, out = results[-1]
        return "", [*results[:-1], (call, f"{out}\n{NOT_SENT}")]

    def only_claimed(self, reply: str) -> bool:
        """For an answer without any tool: does it say that an order was carried out?"""
        words = set(self.asked)
        return "✓" in reply or bool(words & ORDERS and not words & QUESTIONS and CLAIMS & set(words_of(reply)))

    async def execute(self, tool, *args, **kwargs):
        try:
            return await tool.fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception:
            # It may have partly happened, so another provider must not retry it.
            self.ctx.touched = self.ctx.touched or tool.changes
            raise

    async def post_log(self, result: str):
        self.ctx.touched = True
        channel = self.ctx.guild.get_channel(self.ctx.store.get(self.ctx.guild.id, "log_channel") or 0)
        if channel:
            try:
                await channel.send(f"**{safe(self.ctx.author.name)}**: {result}\n-# {self.ctx.message.jump_url}"[:2000])
            except Exception as e:      # it's done already, so its answer must not get lost over this
                log.warning("couldn't write to the log channel: %r", e)


# ── Without a command ────────────────────────────────────────────────────────

def stand_in(guild: discord.Guild, author: discord.Member, link: str, channel=None, message_id: int = 0):
    """Takes the place of the command message when nobody typed one."""
    return SimpleNamespace(guild=guild, author=author, channel=channel, content="", id=message_id, jump_url=link,
                           mentions=[], role_mentions=[], channel_mentions=[])


def pressed(interaction: discord.Interaction) -> ToolRunner:
    """For buttons and menus: whoever pressed it does it, as far as their own Discord permissions go."""
    card = interaction.message
    press = stand_in(interaction.guild, interaction.user, card.jump_url, interaction.channel, card.id)
    return ToolRunner(Context(interaction.client, interaction.client.store, press, by_hand=True))


def to_them(error: str) -> str:
    """Problems are worded for the AI. This is for when the person sees them directly."""
    said = error.removeprefix("ERROR: ")
    for about, direct in (("the person asking doesn't", "you don't"), ("the person asking", "you"),
                          ("the asker's top role", "your top role"), ("the asker's", "yours"),
                          ("they aren't", "you aren't")):
        said = said.replace(about, direct)
    return said
