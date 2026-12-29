import importlib.util
import os
import sqlite3
import time
from pathlib import Path

import pytest

from conftest import BOB, BOBBY, OWNER, said_in
from yahoo import cards, config, upkeep
from yahoo.ai import AllProvidersFailed


@pytest.fixture
def down(world, monkeypatch):
    """Makes the AI fail while down[0] is true."""
    state, real = [True], world.brain.run

    async def run(*args, **kwargs):
        if state[0]:
            raise AllProvidersFailed
        world.brain.script[:] = world.brain.script or ["hi"]
        return await real(*args, **kwargs)
    monkeypatch.setattr(world.brain, "run", run)
    return state


def text_of(view):
    return said_in({"components": view.to_components()})


def dms(world):
    return [said_in(b) for m, p, b, _ in world.requests if m == "POST" and p == "/channels/900000000000000000/messages"]


async def test_server_limit_skips_mods(world, monkeypatch):
    monkeypatch.setattr(config, "SERVER_PER_MINUTE", 2)
    assert await world.says(BOB, "yahoo hi", "hi") and await world.says(BOBBY, "yahoo hi", "hi")
    assert await world.says(BOB, "yahoo hi", "hi") is None
    assert world.did("PUT", "/reactions/")
    assert await world.says(OWNER, "yahoo hi", "hi")
    times = next(iter(world.bot.server_chats.values()))
    times[0] -= 61
    assert await world.says(BOB, "yahoo hi", "hi")


async def test_daily_server_limit(world, monkeypatch):
    monkeypatch.setattr(config, "SERVER_PER_DAY", 1)
    assert await world.says(BOB, "yahoo hi", "hi")
    times = next(iter(world.bot.server_chats.values()))
    times[0] -= 3600
    assert await world.says(BOBBY, "yahoo hi", "hi") is None
    times[0] -= 86400
    assert await world.says(BOBBY, "yahoo hi", "hi")


async def test_backup_once_a_day_and_old_ones_go(world, tmp_path):
    folder = tmp_path / "backups"
    world.store.warn(1, 2, 3, "spam")
    folder.mkdir()
    for day in range(1, 10):
        (folder / f"yahoo-2020-01-0{day}.db").touch()
    (folder / "mine.db").touch()
    made = world.store.backup(folder, 7)
    copy = sqlite3.connect(made)
    assert copy.execute("SELECT reason FROM warnings").fetchone()[0] == "spam"
    copy.close()
    assert world.store.backup(folder, 7) is None
    assert len(list(folder.glob("yahoo-*.db"))) == 7 and (folder / "mine.db").exists()


async def test_owner_hears_once_when_ai_is_down_and_back(world, down):
    up = world.bot.upkeep
    assert "offline" in await world.says(BOB, "yahoo hi")
    await up.check_ai()
    assert not dms(world)           # too early
    for _ in range(2):
        up.next_probe = 0
        await up.check_ai()
    assert len(dms(world)) == 1 and "AI isn't answering" in dms(world)[0]
    down[0], up.next_probe = False, 0
    await up.check_ai()
    assert "working again" in dms(world)[-1] and up.ai_down_since is None


async def test_a_short_hiccup_tells_nobody(world, down):
    await world.says(BOB, "yahoo hi")
    down[0] = False
    await world.says(BOB, "yahoo hi", "hi")
    assert world.bot.upkeep.ai_down_since is None and not dms(world)


async def test_heartbeat_only_while_connected(world, tmp_path, monkeypatch):
    monkeypatch.setattr(upkeep, "HEARTBEAT", tmp_path / "heartbeat")
    world.bot.upkeep.beat()
    assert not (tmp_path / "heartbeat").exists()
    await world.bot.on_resumed()
    world.bot.upkeep.beat()
    assert (tmp_path / "heartbeat").exists()


async def test_watch_tells_once_when_down_and_back(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("watch", Path(__file__).parent.parent / "ops" / "watch.py")
    watch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watch)
    sent, beat = [], tmp_path / "heartbeat"
    monkeypatch.setattr(watch, "DATA", tmp_path)
    monkeypatch.setattr(watch, "TOLD", tmp_path / "down_alert")
    monkeypatch.setattr(watch, "tell_owner", lambda kind, *details: sent.append(getattr(cards, kind)(*details)))
    now = time.time()
    assert watch.check(now) == "never started"
    beat.touch()
    watch.check(now)
    assert sent == []
    os.utime(beat, (now - 400, now - 400))
    watch.check(now)
    watch.check(now)
    assert len(sent) == 1 and "is offline" in text_of(sent[0])
    assert f"**Last seen** · <t:{int(now - 400)}:R>" in text_of(sent[0])
    os.utime(beat, (now, now))
    watch.check(now)
    watch.check(now)
    assert len(sent) == 2 and "back online" in text_of(sent[1])
    assert "**Was offline for** · 6 minutes" in text_of(sent[1])


def test_how_long_it_lasted():
    assert [cards.lasted(s) for s in (5, 60, 3600, 5400, 90000)] == [
        "1 minute", "1 minute", "1 hour", "1 hour 30 minutes", "1 day 1 hour"]
