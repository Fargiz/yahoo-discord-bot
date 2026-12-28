"""Reports: a member replies "yahoo report this" to a message, and the staff gets it with buttons. No AI."""

import logging
import re
import time
from collections import defaultdict, deque

import discord
from discord import ui

from . import config
from .actions import minutes_text
from .cards import GREEN, GREY, RED
from .setup_card import is_public
from .toolkit import NAME, TROUBLE, is_mod, pressed, safe, to_them, words_in

log = logging.getLogger("yahoo.reports")

STATUS = 100        # the ID of the line on the card that says what the staff did
QUOTED_LINES = 20   # of the reported message. The card links to all of it
# "report this", "can you report him pls, he's spamming", "he's a scammer, report that". Not "did you report him?"
WANTED = re.compile(
    r"(?:^|(?<=[,.!;:]))\s*(?:@\S+\s+)*"
    r"(?:(?:hey|hi|yo|ok|pls|plz|please|just|can|could|would|you|u|i|i'd|wanna|want|need|like|to|and|then)\s+)*"
    r"report\b(?:\s+(?:this|that|it|him|her|them)\b)?(?:\s+(?:guy|person|user|member|message|msg|one)\b)?"
    r"(?:\s+to\s+(?:the\s+)?(?:staff|mods?|moderators?|admins?|owner)\b)?"
    r"\s*(?:[,.:!?]|(?:for|because|cause|cuz|bc|since|as)\b)?", re.IGNORECASE)


def reason_in(said: str) -> str | None:
    """Why they report it, which can be nothing. None if they don't want to report anything."""
    said = " ".join(re.sub(r"(?i)\b(pls|plz|please|thanks|thx|ty)\b", " ", NAME.sub(" ", said)).split()).lstrip(" ,.!:")
    found = WANTED.search(said)
    if not found:
        return None
    return " ".join(f"{said[:found.start()]} {said[found.end():]}".split()).strip(" ,.!?;:-")[:300]


class ReportButton(ui.DynamicItem[ui.Button], template=(
        r"report:(?P<what>delete|mute|ignore):(?P<channel>\d+):(?P<message>\d+):(?P<author>\d+)")):
    """All it needs is in its ID, so it still works after a restart."""

    LOOKS = {"delete": ("Delete it", discord.ButtonStyle.danger),
             "mute": (f"Mute for {minutes_text(config.REPORT_MUTE_MINUTES)}", discord.ButtonStyle.primary),
             "ignore": ("Ignore", discord.ButtonStyle.secondary)}

    def __init__(self, what: str, channel: int, message: int, author: int):
        label, style = self.LOOKS[what]
        super().__init__(ui.Button(label=label, style=style, custom_id=f"report:{what}:{channel}:{message}:{author}"))
        self.what, self.channel_id, self.message_id, self.author_id = what, channel, message, author

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["what"], int(match["channel"]), int(match["message"]), int(match["author"]))

    async def callback(self, interaction):
        await interaction.response.defer()
        async with interaction.client.lock_for(interaction.message.id):
            # As it is now: someone else may have pressed a button a second ago
            view = ui.LayoutView.from_message(await interaction.original_response(), timeout=None)
            buttons = {b.custom_id.split(":")[1]: b for b in view.walk_children()
                       if isinstance(b, ui.Button) and b.custom_id}
            if self.what not in buttons or buttons[self.what].disabled:
                return
            who, result = interaction.user, "ignored it"
            if self.what == "ignore":
                have = interaction.permissions
                if not (is_mod(interaction.client.store, who) or have.manage_messages or have.moderate_members):
                    result = "ERROR: that's up to the staff"
            elif self.what == "delete":
                result = await pressed(interaction).call(
                    "delete_message", {"message": str(self.message_id), "channel": str(self.channel_id)})
            else:
                result = await pressed(interaction).call("mute_member", {
                    "member": str(self.author_id), "minutes": config.REPORT_MUTE_MINUTES, "reason": "a reported message"})
            if result.startswith("ERROR"):
                await interaction.followup.send(to_them(result), ephemeral=True)
                return
            box, status = view.children[0], view.find_item(STATUS)
            earlier = f"{status.content}\n" if status.content.startswith("✓") else ""
            status.content = f"{earlier}✓ **{safe(who.name)}** {result}"
            box.accent_colour = GREY if self.what == "ignore" else GREEN
            for what, button in buttons.items():
                button.disabled = button.disabled or what in (self.what, "ignore") or self.what == "ignore"
            view.stop()     # ReportButton answers the presses, this copy doesn't have to
            await interaction.edit_original_response(view=view)


def card(bad: discord.Message, reporter: discord.Member, why: str, public: bool) -> ui.LayoutView:
    """What the staff sees. `public`: ordinary members can see it too, so it doesn't say who reported it."""
    author = bad.author
    said = [line for line in safe(words_in(bad))[:1500].splitlines() if line.strip()] or ["nothing I can show"]
    if len(said) > QUOTED_LINES:
        said[QUOTED_LINES:] = ["..."]
    by = "Someone reported it" if public else f"Reported by {reporter.mention} ({safe(reporter.name)})"
    lines = [f"### 🚩 Reported message\n{author.mention} ({safe(author.name)}) in {bad.channel.mention}, "
             f"<t:{int(bad.created_at.timestamp())}:R>:",
             "\n".join(f"> {line}" for line in said),
             f"{by}: {safe(why)}" if why else by]
    buttons = [ReportButton(what, bad.channel.id, bad.id, author.id) for what in ReportButton.LOOKS
               if what != "mute" or isinstance(author, discord.Member) and not author.bot]
    buttons.append(ui.Button(label="Go to it", url=bad.jump_url))
    box = ui.Container(*map(ui.TextDisplay, lines), ui.TextDisplay("-# Nobody has dealt with it yet", id=STATUS),
                       ui.ActionRow(*buttons), accent_colour=RED)
    return ui.LayoutView(timeout=None).add_item(box)


class Reports:
    def __init__(self, bot):
        self.bot = bot
        self.recent = defaultdict(deque)        # member → times
        self.known: set[int] = set()            # messages the staff already has

    def wanted(self, message: discord.Message, said: str, mod: bool) -> bool:
        """The staff may say "report" for other things, so from them it only counts as a reply."""
        if not message.guild:
            return False
        if message.reference:
            return reason_in(said) is not None
        return not mod and bool(re.match(r"\W*report\b", NAME.sub(" ", said).strip(), re.IGNORECASE))

    def too_many(self, user_id: int) -> bool:
        times, now = self.recent[user_id], time.monotonic()
        while times and now - times[0] > 3600:
            times.popleft()
        return len(times) >= config.REPORTS_PER_HOUR

    async def handle(self, message: discord.Message, _mod: bool):
        problem = await self.pass_on(message)
        if problem:
            await message.reply(problem)
            return
        try:
            await message.delete()      # so the channel doesn't see who reported what
        except TROUBLE:
            pass
        await message.channel.send("thanks, the staff has it now.", delete_after=config.THANKS_SECONDS)

    async def pass_on(self, message: discord.Message) -> str | None:
        """Returns what went wrong, if anything did."""
        guild, store = message.guild, self.bot.store
        if not message.reference:
            return f"reply to the message you mean with `{config.TRIGGER_WORD} report this`, and the staff gets it"
        channel = guild.get_channel(store.get(guild.id, "log_channel") or 0)
        if not channel:
            return ("i can't pass reports on here yet, so tell the staff yourself"
                    f"\n-# to change that, the owner can say `{config.TRIGGER_WORD} setup` and pick a log channel")
        bad = await self.bot.replied_message(message)
        if not bad:
            return "i can't find that message, it may be gone already. tell the staff yourself"
        if bad.author.id == self.bot.user.id:
            return "that one's mine. if something's wrong with it, tell the staff"
        if bad.author.id == message.author.id:
            return "that's your own message"
        if bad.id in self.known:
            return None
        if self.too_many(message.author.id):
            return "that's a lot of reports for one hour. if it's urgent, message the staff yourself"
        self.known.add(bad.id)      # first, so two people at once don't make two cards
        try:
            await channel.send(view=card(bad, message.author, reason_in(self.bot.readable(message)) or "", is_public(channel)))
        except TROUBLE as e:
            self.known.discard(bad.id)
            log.warning("couldn't pass on a report in %s: %r", guild, e)
            return "i couldn't pass that on, so tell the staff yourself"
        self.recent[message.author.id].append(time.monotonic())
        if len(self.known) > 5000:
            self.known = {bad.id}
        return None
