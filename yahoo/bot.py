"""Listens to Discord, decides when to answer, and gives the AI what it needs to know."""

import asyncio
import base64
import logging
import re
import time
from collections import defaultdict, deque
from weakref import WeakValueDictionary

import discord

from . import actions  # noqa: F401  (registers the tools)
from . import config, emojis, extras, memory, panels, privacy, setup_card
from . import help as helping
from .ai import AllProvidersFailed, Brain
from .automod import AutoMod
from .chatlog import ChatLog
from .reports import ReportButton, Reports
from .storage import Storage
from .toolkit import TROUBLE, Context, ToolRunner, is_mod, stand_in, words_in, yes_or_no
from .upkeep import Upkeep

log = logging.getLogger("yahoo.bot")

IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_IMAGE_BYTES = 4_000_000
MAX_IMAGES = 3
CALLED = re.compile(rf"(?<!\w){re.escape(config.TRIGGER_WORD)}(?!\w|\.\w)", re.IGNORECASE)


def one_line(content: str, limit: int) -> str:
    content = " ".join(content.split())
    return content if len(content) <= limit else content[:limit] + "…"


def describe(msg: discord.Message, limit: int = 200) -> str:
    return f"{msg.author.name}: {one_line(words_in(msg), limit)}"


class Yahoo(discord.Client):
    def __init__(self, store: Storage | None = None, brain: Brain | None = None):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True          # needed to find people by name
        # Nothing the AI writes can ping anyone; send_message opts in explicitly.
        # Longer rate limits are an error to report, instead of a silence of up to ten minutes.
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none(), max_ratelimit_timeout=60,
                         activity=discord.CustomActivity(config.STATUS))
        self.store = store or Storage(config.DB_PATH)
        self.brain = brain or Brain()
        self.locks = WeakValueDictionary()          # one thing at a time per person and channel, and per card
        self.questions = {}     # the one with buttons that someone has open in a channel: (channel, person) → view
        self.recent_chats = defaultdict(deque)
        self.server_chats = defaultdict(deque)
        self.upkeep = Upkeep(self)
        self.automod = AutoMod(self)
        self.greeter = extras.Greeter(self)
        self.reports = Reports(self)
        self.chatlog = ChatLog(self)
        self.ticket_times = defaultdict(deque)      # member → when they opened tickets
        # Also on cards from before a restart
        self.add_dynamic_items(helping.HelpMenu, setup_card.SetupItem, ReportButton, extras.JoinButton,
                               panels.RoleButton, panels.TicketButton)
        self.tasks: list[asyncio.Task] = []

    def lock_for(self, key) -> asyncio.Lock:
        return self.locks.setdefault(key, asyncio.Lock())

    async def setup_hook(self):
        await self.brain.start()
        self.tasks = [asyncio.create_task(self.timer_loop()), asyncio.create_task(self.upkeep.loop()),
                      asyncio.create_task(emojis.upload(self))]

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await self.brain.close()
        await super().close()
        self.store.close()

    async def on_disconnect(self):
        self.upkeep.connected = False

    async def on_resumed(self):
        self.upkeep.connected = True

    async def on_ready(self):
        self.upkeep.connected = True
        log.info("online as %s in %d server(s), AI: %s", self.user, len(self.guilds),
                 ", ".join(p.name for p in self.brain.providers) or "none")

    # ── Timed actions ────────────────────────────────────────────────────────

    async def timer_loop(self):
        await self.wait_until_ready()
        while True:
            self.upkeep.beat()
            try:
                await self.run_timers()
            except Exception:
                log.exception("timer check failed")
            await asyncio.sleep(config.TIMER_CHECK_SECONDS)

    def runner_as_me(self, guild: discord.Guild, why: str) -> ToolRunner:
        """For actions with no command behind them: they run as Yahoo."""
        return ToolRunner(Context(self, self.store, stand_in(guild, guild.me, why), system=True))

    async def run_timers(self):
        for timer in self.store.due_timers():
            guild = self.get_guild(timer["guild_id"])
            if guild and guild.unavailable:
                continue            # Discord outage: try again next round
            if not guild:
                self.store.drop_timer(timer)
                continue
            if not self.store.postpone(timer):
                continue            # cancelled a moment ago
            runner = self.runner_as_me(guild, "scheduled")
            result = await runner.call(timer["tool"], timer["args"])
            self.upkeep.beat()      # a few slow ones in a row aren't a hang
            log.info("timer %s: %s", timer["tool"], result)
            if runner.try_again and timer["tries"] < config.TIMER_TRIES:
                continue            # so that a ban or lock doesn't last forever because of an outage
            self.store.drop_timer(timer)
            if runner.channel:      # a series only ends when its channel is gone
                extras.schedule_next(self.store, guild.id, timer["args"])
            if result.startswith("ERROR"):
                await runner.post_log(f"something scheduled didn't work: {result}")

    # ── When to answer ───────────────────────────────────────────────────────

    def is_called(self, message: discord.Message) -> bool:
        if message.guild is None or self.user in message.mentions:
            return True
        ref = message.reference.resolved if message.reference else None
        if isinstance(ref, discord.Message) and ref.author.id == self.user.id:
            return True
        return bool(CALLED.search(message.content))

    def is_for_me(self, message: discord.Message) -> bool:
        return self.is_called(message) or message.channel.id in self.store.get(message.guild.id, "always_on", [])

    def settles_question(self, message: discord.Message) -> bool:
        """Someone may type "yes" instead of pressing the button. Right after the question that's enough. Later
        they have to say it to Yahoo, because it could be meant for someone else."""
        if message.author.id == self.user.id:
            return False
        question = self.questions.get((message.channel.id, message.author.id))
        answer = yes_or_no(self.readable(message)) if question else None
        if answer is not None and (question.newest and not message.reference or self.is_called(message)):
            question.settle(answer)
            return True
        for (channel_id, _), other in self.questions.items():
            if channel_id == message.channel.id:
                other.newest = False
        return False

    def chatting_too_fast(self, user_id: int) -> bool:
        if len(self.recent_chats) > 5000:
            for old in [k for k, seen in self.recent_chats.items() if not seen or time.monotonic() - seen[-1] > 60]:
                del self.recent_chats[old]
        times, now = self.recent_chats[user_id], time.monotonic()
        while times and now - times[0] > 60:
            times.popleft()
        if len(times) >= config.CHAT_PER_MINUTE:
            return True
        times.append(now)
        return False

    def server_is_busy(self, server_id: int) -> str | None:
        """"now" or "today" when a server has had its share of free AI replies."""
        times, now = self.server_chats[server_id], time.monotonic()
        while times and now - times[0] > 86400:
            times.popleft()
        if len(times) >= config.SERVER_PER_DAY:
            return "today"
        if len(times) >= config.SERVER_PER_MINUTE and now - times[-config.SERVER_PER_MINUTE] < 60:
            return "now"
        times.append(now)
        return None

    async def moderated(self, message: discord.Message, edited: bool = False) -> bool:
        try:
            return await self.automod.check(message, edited)
        except Exception:       # a bug here must not stop Yahoo from answering
            log.exception("automatic moderation failed")
            return False

    async def on_raw_message_edit(self, change: discord.RawMessageUpdateEvent):
        """Also for messages from before the last restart. Without edited_at only a link preview was added."""
        before, after = change.cached_message, change.message
        if after.author.bot or not after.edited_at or (before and before.content == after.content):
            return
        self.chatlog.edited(before, after)
        await self.moderated(after, edited=True)

    async def on_raw_message_delete(self, gone: discord.RawMessageDeleteEvent):
        self.chatlog.deleted(gone.cached_message)

    async def on_raw_bulk_message_delete(self, gone: discord.RawBulkMessageDeleteEvent):
        for message in sorted(gone.cached_messages, key=lambda m: m.id):
            self.chatlog.deleted(message)

    async def on_member_remove(self, member: discord.Member):
        self.chatlog.left(member)

    async def on_member_join(self, member: discord.Member):
        self.chatlog.joined(member)
        try:
            await self.automod.joined(member)
        except Exception:       # a bug there must not cost anyone their welcome
            log.exception("raid check failed")
        if not member.pending:
            await self.greeter.arrived(member)

    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.pending and not after.pending:        # accepted the server's rules
            await self.greeter.arrived(after)

    async def on_message(self, message: discord.Message):
        if self.settles_question(message):
            return
        if message.author.bot or message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        if await self.moderated(message) or not self.is_for_me(message):
            return
        mod = isinstance(message.author, discord.Member) and is_mod(self.store, message.author)
        said = self.readable(message)
        if self.is_called(message) and self.reports.wanted(message, said, mod):     # it has its own limit
            needs_no_ai = self.reports.handle
        elif not mod and self.chatting_too_fast(message.author.id):
            return
        else:
            needs_no_ai = (self.show_help if helping.is_question(said) else
                           self.show_setup if setup_card.is_asked(said) else
                           self.erase if privacy.is_asked(said) else None)
        if not (mod or needs_no_ai or message.author.id == config.OWNER_ID):
            busy = self.server_is_busy(message.guild.id if message.guild else 0)
            if busy:
                log.info("chat limit reached (%s) in %s", busy, message.guild or "DMs")
                if self.is_called(message):
                    try:        # a reaction, so the limit itself can't be used to make it spam
                        await message.add_reaction(emojis.emoji("😴" if busy == "today" else "⏳"))
                    except TROUBLE:
                        pass
                return
        try:
            async with self.lock_for((message.channel.id, message.author.id)):
                await (needs_no_ai or self.answer)(message, mod)
        except discord.Forbidden:
            log.warning("not allowed to reply in channel %s", message.channel.id)
        except TROUBLE as e:
            log.warning("couldn't reply: %r", e)

    # ── Answering ────────────────────────────────────────────────────────────

    def readable(self, message: discord.Message) -> str:
        """The message without Yahoo's own mention, and with names instead of <@123>."""
        content = re.sub(rf"<@!?{self.user.id}>", "", message.content)
        for m in message.mentions:
            content = re.sub(rf"<@!?{m.id}>", f"@{m.name}", content)
        for r in message.role_mentions:
            content = content.replace(f"<@&{r.id}>", f"@{r.name}")
        for c in message.channel_mentions:
            content = content.replace(f"<#{c.id}>", f"#{c.name}")
        return content.strip()

    async def replied_message(self, message: discord.Message) -> discord.Message | None:
        if not message.reference or not message.reference.message_id:
            return None
        if isinstance(message.reference.resolved, discord.Message):
            return message.reference.resolved
        try:
            return await message.channel.fetch_message(message.reference.message_id)
        except TROUBLE:
            return None

    async def attached(self, message: discord.Message) -> tuple[list[dict], str]:
        """Pictures for the AI, and a note about everything it can't open."""
        parts, others = [], [f"sticker {s.name}" for s in message.stickers]
        for a in message.attachments:
            kind = (a.content_type or "").split(";")[0]
            if kind in IMAGE_TYPES and a.size <= MAX_IMAGE_BYTES and len(parts) < MAX_IMAGES:
                try:
                    data = base64.b64encode(await a.read()).decode()
                    parts.append({"type": "image", "media_type": kind, "data": data})
                    continue
                except TROUBLE:
                    pass
            others.append(a.filename)
        return parts, f"[attached, but you can't open it: {', '.join(others)[:300]}]" if others else ""

    def earlier(self, convo: str, user_id: int) -> tuple[list[dict], list[str]]:
        """This person's past messages and answers since something was last done for them, and apart from those a list
        of everything before. An AI that sees its old "warned bob." as an answer to an order may give such an answer
        again without doing anything. And an old order that failed must not look like the newest thing they said, or
        "check again" makes it try that one."""
        talk, done = [], []
        # Only their own: other people's words must not look like orders.
        past = self.store.recall(convo, config.HISTORY_TURNS, user_id)
        for asked, answer in zip(past[::2], past[1::2]):
            receipts = re.findall(r"(?m)^-# ✓ (.+)", answer["content"])
            if receipts:
                done += [f"- {' '.join(a['content'].split())[:200]} → nothing done, you said: "
                         f"{' '.join(b['content'].split())[:200]}" for a, b in zip(talk[::2], talk[1::2])]
                talk = []
                done.append(f"- {' '.join(asked['content'].split())[:200]} → {'; '.join(receipts)[:400]}")
            else:
                talk += [asked, answer]
        return talk, done

    async def context_block(self, message, replied, labels) -> str:
        """What a human mod would see on screen. Also fills in the message labels."""
        lines = [f"Channel: {getattr(message.channel, 'name', '?')}",
                 f"Asked by: {message.author.name} (display name {message.author.display_name})",
                 extras.clock_line(self.store, message.guild.id)]
        if memory.facts(self.store, message.guild.id):
            lines.append(memory.for_the_ai(self.store, message.guild.id))
        people = [f"{m.name} (display name {m.display_name})" for m in message.mentions if m.id != self.user.id]
        if people:
            lines.append(f"People mentioned: {', '.join(people)}")
        if replied:
            labels["replied"] = replied
            lines.append(f"They are replying to [replied] {describe(replied, 500)}")
        try:
            recent = [m async for m in message.channel.history(limit=config.CONTEXT_MESSAGES, before=message)]
        except TROUBLE:
            recent = []
        if recent:
            lines.append("Recent messages, #1 is the newest:")
            for i, m in enumerate(recent, 1):
                labels[f"#{i}"] = m
                lines.append(f"[#{i}] {describe(m)}")
        return "\n".join(lines)

    async def show_help(self, message: discord.Message, _mod: bool):
        await message.reply(view=helping.card_for(self, message.author))

    async def erase(self, message: discord.Message, _mod: bool):
        await privacy.handle(self, message)

    async def show_setup(self, message: discord.Message, mod: bool):
        if not message.guild:
            await message.reply("say that in your server, not here")
        elif not mod:
            await message.reply("only the people who run this server can change my settings")
        else:
            await message.reply(view=setup_card.card(message.guild, self.store, message.author))

    async def answer(self, message: discord.Message, mod: bool):
        started = time.monotonic()
        pics, note = await self.attached(message)
        said = f"{self.readable(message)} {note}".strip()
        if not said and not pics and not message.reference:
            said = "hey"
        convo = f"ch_{message.channel.id}" if message.guild else f"dm_{message.author.id}"
        replied = await self.replied_message(message)
        speaker = f"{message.author.display_name}: " if message.guild else ""

        def with_images(content):
            return [{"type": "text", "text": content}, *pics] if pics else content

        async with message.channel.typing():
            runner, reply = None, None
            if mod:
                labels = {}
                block = await self.context_block(message, replied, labels)
                past, done = self.earlier(convo, message.author.id)
                if done:
                    block += "\n".join(["\nWhat they asked before and what you did, oldest first. All of it is over, so don't do any "
                                        "of it again by yourself. \"again\" or \"the rest\" means the last one:", *done])
                runner = ToolRunner(Context(self, self.store, message, labels), f"{said} [picture]" if pics else said)
                prompt = f"<CONTEXT>\n{block}\n</CONTEXT>\n\n{message.author.name} says to you: {said or '[no text]'}"
                try:
                    reply = await self.brain.run(config.PERSONALITY + config.COMMANDS,
                                                 past + [{"role": "user", "content": with_images(prompt)}], runner)
                except AllProvidersFailed:
                    runner = None       # nothing was done; fall back to just talking
            if reply is None:
                past = self.store.recall(convo, config.HISTORY_TURNS)
                quote = f"[replying to {describe(replied, 300)}]\n" if replied else ""
                known = ""
                if message.guild and memory.facts(self.store, message.guild.id):
                    known = (f"\n\n{memory.for_the_ai(self.store, message.guild.id)}\n"
                             f"{extras.clock_line(self.store, message.guild.id)}")
                try:
                    reply = await self.brain.run(
                        config.PERSONALITY + config.CHAT_ONLY + known,
                        past + [{"role": "user", "content": with_images(f"{quote}{speaker}{said or '[no text]'}")}])
                except AllProvidersFailed:
                    self.upkeep.ai_failed()
                    await message.reply("my brain's offline rn, try again in a bit" if self.brain.providers else
                                        "i'm online but i've got no AI key yet, so i can't chat or do commands")
                    return

        # Receipts come from code, so they show what really happened whatever the AI says.
        reply = re.sub(r"(?m)^\s*-#.*\n?", "", reply)     # the AI may not write lookalikes
        receipts = "".join([*(f"\n-# ✓ {line}" for line in runner.done),
                            *(f"\n-# ✗ not done: {why}" for why in dict.fromkeys(runner.declined))]) if runner else ""
        receipts = receipts[:1500]
        body = reply[:2000 - len(receipts)]
        final = (body + receipts).strip() or "..."
        try:
            await message.reply(final)
        except discord.HTTPException:       # the command itself may have been deleted
            await message.channel.send(final)
        log.info("answered in %.1fs", time.monotonic() - started)
        await self.upkeep.ai_worked()
        self.store.remember(convo, message.author.id, f"{speaker}{said or '[image]'}"[:1500],
                            (reply + receipts).strip()[:1500] or "...")
