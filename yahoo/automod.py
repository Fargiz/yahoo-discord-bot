"""Moderation without being asked: spam, scams, invites and raids. Plain rules, no AI.

Every rule is off until someone turns it on for their server (set_automod).
"""

import difflib
import logging
import re
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

import discord

from . import cards, config
from .toolkit import TROUBLE, is_mod, safe

log = logging.getLogger("yahoo.automod")

RULES = {"spam": "spam", "scams": "scam links", "invites": "invites to other servers",
         "raids": "raid alerts", "warnings": "automatic mutes for warnings"}

# The lengths are limited so that no message can keep Yahoo busy for long.
URL = re.compile(r"https?://[^\s<>\])]+", re.IGNORECASE)
MASKED = re.compile(r"\[([^\]]{1,300})\]{1,5}\(\s{0,5}<?(https?://[^\s<>)]+)", re.IGNORECASE)
NAMED_SITE = re.compile(r"\b((?:[\w-]{1,63}\.){1,5}[a-z]{2,24})\b", re.IGNORECASE)
INVITE = re.compile(r"(?:discord\.gg|discord(?:app)?\.com/invite)/([\w-]+)", re.IGNORECASE)
OFFICIAL = ("discord.com", "discord.gg", "discord.gift", "discord.new", "discord.media", "discordapp.com",
            "discordapp.net", "discordstatus.com", "dis.gd", "steampowered.com", "steamcommunity.com")
COPIED = ("discord", "discordapp", "steamcommunity", "steampowered")
REAL_WORDS = {"discard", "discards", "discover"}
# Talking about free Robux next to one of these is a GIF or a video, not a trap.
HARMLESS = ("tenor.com", "giphy.com", "klipy.com", "youtube.com", "youtu.be", "twitch.tv", "roblox.com", "spotify.com")
BAIT = re.compile(r"\b(free|gift|claim|airdrop|giveaway)\b.{0,60}\b(nitro|robux|steam\s*(gift|card)|usdt|crypto)\b"
                  r"|\b(nitro|robux|steam\s*(gift|card))\b.{0,60}\b(free|gift|claim|airdrop|giveaway)\b",
                  re.IGNORECASE | re.DOTALL)


def host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def official(name: str, sites=OFFICIAL) -> bool:
    return any(name == site or name.endswith("." + site) for site in sites)


def imitates(name: str) -> bool:
    """dlscord.com, steamcomunity.com and the like."""
    for label in name.split(".")[:-1]:
        if label in REAL_WORDS or any(real in label for real in COPIED):
            continue            # discordpy or discords is a name of its own, not a misspelling
        for real in COPIED:
            if (abs(len(label) - len(real)) <= 1
                    and difflib.SequenceMatcher(None, label, real).ratio() >= 0.8):
                return True
    return False


def scam(text: str) -> bool:
    hosts = [h for h in map(host, URL.findall(text)) if h and not official(h)]
    if any(map(imitates, hosts)):
        return True
    for shown, url in MASKED.findall(text):     # [steamcommunity.com/gift](https://somewhere-else)
        if not official(host(url)) and any(official(n.lower()) for n in NAMED_SITE.findall(shown)):
            return True
    return any(not official(h, HARMLESS) for h in hosts) and bool(BAIT.search(text))


def written(message: discord.Message) -> str:
    """What they typed or forwarded."""
    return "\n".join([message.content, *(s.content for s in message.message_snapshots)]).strip()


class AutoMod:
    def __init__(self, bot):
        self.bot = bot
        self.recent = defaultdict(deque)        # (server, member) → (time, message)
        self.strikes = defaultdict(deque)       # (server, member) → times
        self.joins = defaultdict(deque)         # server → (time, account is new)
        self.raid_told: dict[int, float] = {}
        self.own_invites: dict[str, bool] = {}

    def rules(self, guild_id: int) -> dict:
        return self.bot.store.get(guild_id, "automod", {})

    def exempt(self, message) -> bool:
        member, channel = message.author, message.channel
        channel_ids = {channel.id, getattr(channel, "parent_id", None), getattr(channel, "category_id", None)}
        # Channels newer than the Discord library have no permissions of their own there
        new_kind = isinstance(channel, discord.PartialMessageable)
        have = member.guild_permissions if new_kind else channel.permissions_for(member)
        return (member.id == message.guild.owner_id or is_mod(self.bot.store, member)
                or have.manage_messages
                or bool(channel_ids & set(self.bot.store.get(message.guild.id, "automod_ignored", []))))

    async def check(self, message: discord.Message, edited: bool = False) -> bool:
        """True if the message broke a rule and was dealt with."""
        if not message.guild or message.webhook_id or not isinstance(message.author, discord.Member):
            return False
        on = self.rules(message.guild.id)
        if not any(on.get(r) for r in ("spam", "scams", "invites")) or self.exempt(message):
            return False
        if on.get("scams") and scam(written(message)):
            await self.punish(message, [message], "a scam link")
        elif on.get("invites") and await self.foreign_invite(message):
            await self.punish(message, [message], "an invite to another server")
        elif on.get("spam") and not edited and (found := self.spam(message)):
            await self.punish(message, *found)
        else:
            return False
        return True

    def spam(self, message) -> tuple[list, str] | None:
        now, key = time.monotonic(), (message.guild.id, message.author.id)
        if len(self.recent) > 5000:
            for old in [k for k, seen in self.recent.items() if not seen or now - seen[-1][0] > config.REPEAT_SECONDS]:
                del self.recent[old]
        seen = self.recent[key]
        seen.append((now, message))
        while now - seen[0][0] > config.REPEAT_SECONDS:
            seen.popleft()
        text = " ".join(written(message).lower().split())
        same = [m for _, m in seen if text and " ".join(written(m).lower().split()) == text]
        fast = [m for t, m in seen if now - t <= config.FLOOD_SECONDS]
        found = None
        if len({m.id for m in message.mentions}) + len(message.role_mentions) >= config.MAX_MENTIONS:
            found = [message], "too many mentions"
        elif len(same) >= config.REPEAT_MESSAGES and len(text) >= 5:
            found = same, "the same message over and over"
        elif len(fast) >= config.FLOOD_MESSAGES:
            found = fast, "messages sent too fast"
        elif message.content and URL.search(message.content) and re.search(r"@(everyone|here)\b", message.content) \
                and not message.mention_everyone:
            found = [message], "a link with an @everyone they can't use"
        if found:
            seen.clear()        # the next strike needs new messages
        return found

    async def foreign_invite(self, message) -> bool:
        for code in list(dict.fromkeys(INVITE.findall(written(message))))[:5]:
            key = f"{message.guild.id}:{code}"
            if key not in self.own_invites:
                try:
                    invite = await self.bot.fetch_invite(code, with_counts=False)
                    ours = bool(invite.guild and invite.guild.id == message.guild.id)
                except discord.NotFound:
                    ours = False
                except TROUBLE:
                    continue            # can't tell, so leave it alone
                if len(self.own_invites) > 2000:
                    self.own_invites.clear()
                self.own_invites[key] = ours
            if not self.own_invites[key]:
                return True
        return False

    async def punish(self, message, messages, what: str):
        guild, member = message.guild, message.author
        now, strikes = time.monotonic(), self.strikes[guild.id, member.id]
        while strikes and now - strikes[0] > config.STRIKE_MINUTES * 60:
            strikes.popleft()
        strikes.append(now)
        count = len(strikes)

        deleted = 0
        for m in messages:
            try:
                await m.delete()
                deleted += 1
            except discord.NotFound:
                pass
            except TROUBLE as e:
                log.warning("couldn't delete in %s: %r", guild, e)
                break
        runner = self.bot.runner_as_me(guild, "automatic moderation")
        if deleted:
            line = f"deleted {deleted} message{'s' * (deleted > 1)} by {safe(member.name)}: {what}"
            self.bot.store.log_action(guild.id, self.bot.user.id, "automod", line)
            await runner.post_log(line)
        if count > 1 and not member.is_timed_out():
            minutes = config.STRIKE_MUTES[min(count - 2, len(config.STRIKE_MUTES) - 1)]
            result = await runner.call("mute_member", {"member": str(member.id), "minutes": minutes, "reason": what})
            if result.startswith("ERROR"):
                log.info("automod couldn't mute in %s: %s", guild, result)
        elif deleted and count == 1:
            try:
                await message.channel.send(f"{member.mention} i removed that: {what}. next time is a mute.",
                                           delete_after=10)
            except TROUBLE:
                pass

    async def joined(self, member: discord.Member):
        guild = member.guild
        if member.bot or not self.rules(guild.id).get("raids"):
            return
        now, joins = time.monotonic(), self.joins[guild.id]
        joins.append((now, (discord.utils.utcnow() - member.created_at).days < config.NEW_ACCOUNT_DAYS))
        while now - joins[0][0] > config.RAID_SECONDS:
            joins.popleft()
        new = sum(is_new for _, is_new in joins)
        if len(joins) < config.RAID_JOINS and new < config.RAID_NEW_ACCOUNTS:
            return
        if now - self.raid_told.get(guild.id, -1e9) < config.RAID_QUIET_MINUTES * 60:
            return
        self.raid_told[guild.id] = now
        card = cards.raid(guild.name, len(joins), new)
        channel = guild.get_channel(self.bot.store.get(guild.id, "log_channel") or 0)
        if channel:
            try:
                await channel.send(embed=discord.Embed.from_dict(card))
            except TROUBLE as e:
                log.warning("couldn't post the raid alert: %r", e)
        await self.bot.upkeep.tell_owner(card)
