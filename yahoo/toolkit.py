"""The safety layer between the AI and Discord.

The AI only suggests calls. This file decides whether each one is allowed:
who asked, whether they and Yahoo hold the Discord permission, role hierarchy,
confirmation, and logging. None of that depends on the AI behaving.
"""

import logging
import re
from dataclasses import dataclass, field

import discord

from . import config

log = logging.getLogger("yahoo.tools")


class ToolError(Exception):
    """A refusal or problem, worded so it can be shown to the user."""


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
    hidden: bool = False    # only for timers, the AI never sees it

    @property
    def schema(self) -> dict:
        return {"name": self.name, "description": self.description,
                "parameters": {"type": "object", "properties": self.params, "required": self.required}}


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


def clean_args(tool: Tool, raw: dict) -> dict:
    """Models are sloppy with types, so coerce what's obvious and reject the rest."""
    args = {}
    for key, spec in tool.params.items():
        value = raw.get(key)
        if value is None or value == "":
            continue
        try:
            if spec["type"] == "integer":
                value = int(value)
            elif spec["type"] == "boolean":
                value = value if isinstance(value, bool) else str(value).lower() == "true"
            else:
                value = str(value).strip()
        except (TypeError, ValueError):
            raise ToolError(f"{key} must be a whole number")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError(f"{key} must be one of: {', '.join(spec['enum'])}")
        args[key] = value
    missing = [k for k in tool.required if k not in args]
    if missing:
        raise ToolError(f"missing: {', '.join(missing)}")
    return args


# ── Name matching ────────────────────────────────────────────────────────────

def pick(query: str, items, names, kind: str, label=str):
    """Exact match first, then a unique partial match. Never guesses between several."""
    q = query.lower().strip()
    if not q:
        raise ToolError(f"which {kind}?")
    items = list(items)
    lowered = [(i, [n.lower() for n in names(i) if n]) for i in items]
    found = ([i for i, ns in lowered if q in ns]
             or [i for i, ns in lowered if any(n.startswith(q) for n in ns)]
             or [i for i, ns in lowered if any(q in n for n in ns)])
    if not found:
        raise ToolError(f"no {kind} matches '{query}'")
    if len(found) > 1:
        options = ", ".join(label(i) for i in found[:8])
        raise ToolError(f"several {kind}s match '{query}': {options}. Ask which one.")
    return found[0]


def id_in(query: str) -> int | None:
    m = re.fullmatch(r"<?[@#&!]*(\d{15,21})>?", query.strip())
    return int(m.group(1)) if m else None


def safe(name) -> str:
    return discord.utils.escape_markdown(str(name))


# ── Confirm buttons ──────────────────────────────────────────────────────────

class ConfirmView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=config.CONFIRM_SECONDS)
        self.user_id = user_id
        self.answer: bool | None = None

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("not your call", ephemeral=True)
        return False

    async def finish(self, interaction, answer):
        self.answer = answer
        self.stop()
        await interaction.response.edit_message(view=None)

    @discord.ui.button(label="Do it", style=discord.ButtonStyle.danger)
    async def yes(self, interaction, _button):
        await self.finish(interaction, True)

    @discord.ui.button(label="Nah", style=discord.ButtonStyle.secondary)
    async def no(self, interaction, _button):
        await self.finish(interaction, False)


# ── Context: one command from one person ─────────────────────────────────────

@dataclass
class Context:
    client: discord.Client
    store: object
    message: discord.Message
    labels: dict[str, discord.Message] = field(default_factory=dict)  # "replied", "#3" → message
    touched: bool = False
    undo: tuple[str, dict] | None = None    # set by an action: the tool call that reverses it
    undoing: bool = False
    system: bool = False                    # a timer finishing something that was approved earlier
    read_only: bool = False                 # set after reading a lot of other people's messages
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

    async def confirm(self, question: str):
        self.touched = True     # never ask the same thing twice through another provider
        view = ConfirmView(self.author.id)
        prompt = await self.message.reply(question[:1900], view=view)
        await view.wait()
        if view.answer:
            return
        if view.answer is None:
            await prompt.edit(view=None)
        raise ToolError("not done: they pressed no" if view.answer is False
                        else "not done: nobody confirmed in time")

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
        return pick(query.lstrip("@"), self.guild.members,
                    lambda m: (m.name, m.display_name, m.global_name), "member",
                    lambda m: f"{m.display_name} (username {m.name})")

    def role(self, query: str) -> discord.Role:
        role_id = id_in(query)
        role = self.guild.get_role(role_id) if role_id else None
        role = role or pick(query.lstrip("@"), self.guild.roles, lambda r: (r.name,), "role",
                            lambda r: r.name)
        if role.is_default():
            raise ToolError("that's the everyone role, can't use that")
        return role

    def channel(self, query: str | None):
        if not query or query.lower() in ("here", "this", "current"):
            return self.message.channel
        channel_id = id_in(query)
        found = self.guild.get_channel_or_thread(channel_id) if channel_id else None
        return found or pick(query.lstrip("#").replace(" ", "-") if "#" in query else query,
                             [*self.guild.channels, *self.guild.threads],
                             lambda c: (c.name, c.name.replace("-", " ")), "channel", lambda c: c.name)

    async def find_message(self, query: str, channel) -> discord.Message:
        label = query.lower().strip()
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
    def __init__(self, ctx: Context):
        self.ctx = ctx
        ctx.runner = self
        self.done: list[str] = []       # receipts, written by code and not by the AI
        self.schemas = [t.schema for t in TOOLS.values()
                        if not t.hidden and (ctx.is_owner or not t.owner_only)]

    @property
    def touched(self) -> bool:
        return self.ctx.touched

    def check_perms(self, tool: Tool, channel):
        for who, member in (("the person asking doesn't", self.ctx.author), ("I don't", self.ctx.guild.me)):
            have = channel.permissions_for(member) if channel is not None else member.guild_permissions
            for perm in tool.perms:
                if not getattr(have, perm):
                    raise ToolError(f"{who} have the '{perm.replace('_', ' ')}' permission")

    async def call(self, name: str, raw: dict | None) -> str:
        ctx = self.ctx
        try:
            tool = TOOLS.get(name)
            if not tool or (tool.hidden and not ctx.system):
                raise ToolError(f"there is no tool called {name}")
            if raw is None:
                raise ToolError("arguments were not valid JSON, try again")
            if not ctx.system and (not is_mod(ctx.store, ctx.author) or (tool.owner_only and not ctx.is_owner)):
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
                channel = ctx.channel(args.pop("channel", None))
                self.check_perms(tool, channel)
                result = await self.execute(tool, ctx, channel, **args)
            else:
                self.check_perms(tool, None)
                result = await self.execute(tool, ctx, **args)
        except ToolError as e:
            return f"ERROR: {e}"
        except discord.Forbidden:
            return "ERROR: Discord refused, I'm missing a permission or my role is too low"
        except discord.HTTPException as e:
            log.warning("%s failed: %s", name, e)
            return f"ERROR: Discord said no: {e.text or e.status}"
        except AttributeError:
            log.exception("%s doesn't fit this channel type", name)
            return "ERROR: that doesn't work in this kind of channel"
        except Exception:
            log.exception("%s crashed", name)
            return "ERROR: something broke on my side"

        if tool.changes:
            self.done.append(result)
            ctx.store.log_action(ctx.guild.id, ctx.author.id, name, result, ctx.message.id,
                                 None if ctx.undoing else ctx.undo, undone=ctx.undoing)
            await self.post_log(result)
        return result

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
        channel_id = self.ctx.store.get(self.ctx.guild.id, "log_channel")
        channel = self.ctx.guild.get_channel(channel_id) if channel_id else None
        if channel:
            try:
                await channel.send(f"**{safe(self.ctx.author.name)}**: {result}\n-# {self.ctx.message.jump_url}"[:2000])
            except discord.HTTPException as e:
                log.warning("couldn't write to the log channel: %s", e)
