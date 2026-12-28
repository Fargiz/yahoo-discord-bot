"""Looks after the bot itself: signs of life, daily backups, and telling the owner when the AI is down."""

import asyncio
import logging
import os
import socket
import time

import discord

from . import cards, config
from .ai import AllProvidersFailed

log = logging.getLogger("yahoo.upkeep")

HEARTBEAT = config.DB_PATH.parent / "heartbeat"     # read by ops/watch.py
BACKUPS = config.DB_PATH.parent / "backups"


def tell_systemd(state: str):
    """Lets systemd restart the bot if it ever hangs. Does nothing anywhere else."""
    address = os.getenv("NOTIFY_SOCKET")
    if address:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect("\0" + address[1:] if address[0] == "@" else address)
            s.send(state.encode())


class Upkeep:
    def __init__(self, bot):
        self.bot = bot
        self.connected = False
        self.ai_down_since: float | None = None
        self.next_probe = 0.0
        self.alerted = False

    def beat(self):
        try:
            tell_systemd("WATCHDOG=1")
            if self.connected:
                HEARTBEAT.write_text(str(int(time.time())))
        except OSError as e:
            log.warning("couldn't send a sign of life: %s", e)

    def ai_failed(self):
        if self.ai_down_since is None and self.bot.brain.providers:
            self.ai_down_since = time.monotonic()
            self.next_probe = self.ai_down_since + config.AI_DOWN_MINUTES * 60

    async def ai_worked(self):
        since, self.ai_down_since = self.ai_down_since, None
        if self.alerted:
            self.alerted = False
            await self.tell_owner(cards.ai_back(time.monotonic() - since))

    async def check_ai(self):
        """After a failure nobody may write for hours, so ask the AI something small to find out."""
        if self.ai_down_since is None or time.monotonic() < self.next_probe:
            return
        self.next_probe = time.monotonic() + config.AI_PROBE_MINUTES * 60
        try:
            await self.bot.brain.run("Reply with one word.", [{"role": "user", "content": "hi"}])
        except AllProvidersFailed:
            if not self.alerted:
                self.alerted = await self.tell_owner(cards.ai_down([p.name for p in self.bot.brain.providers]))
        else:
            await self.ai_worked()

    async def tell_owner(self, card: dict) -> bool:
        try:
            owner = self.bot.get_user(config.OWNER_ID) or await self.bot.fetch_user(config.OWNER_ID)
            await owner.send(embed=discord.Embed.from_dict(card))
            return True
        except discord.HTTPException as e:
            log.warning("couldn't DM the owner: %s", e)
            return False

    async def loop(self):
        await self.bot.wait_until_ready()
        while True:
            try:
                saved = self.bot.store.backup(BACKUPS, config.BACKUPS_KEPT)
                if saved:
                    log.info("backup saved: %s", saved.name)
                await self.check_ai()
            except Exception:
                log.exception("upkeep failed")
            await asyncio.sleep(60)
