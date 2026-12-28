"""Outages, broken answers, odd messages and other days when not everything works."""

import asyncio
import datetime
import importlib
import json
import logging
import time
from types import SimpleNamespace

import aiohttp
import discord
import pytest

from conftest import (ADMIN, BOB, BOBBY, BOT, GENERAL, GUILD, MOD, NEWS, OWNER, R, http_error, message, now_id, rule,
                      thread)
from test_extras import do, posts, time_passes
from yahoo import ai, automod, bot, config, extras
from yahoo import help as helping

THREAD, CATEGORY = 3 * 10**17 + 21, 3 * 10**17 + 22
CARD = {"title": "🎉 Nitro", "footer": {"text": "Giveaway"}, "type": "rich"}


def due_yesterday(world):
    """time_passes only changes the clock of the timer, not the time a reminder was planned for."""
    with world.store.db:
        for t in timers(world):
            args = json.dumps({**json.loads(t["args"]), "due": int(time.time()) - 86400 + 60})
            world.store.db.execute("UPDATE timers SET args = ? WHERE id = ?", (args, t["id"]))


def timers(world):
    return [dict(r) for r in world.store.db.execute("SELECT * FROM timers")]


def card(text, by=BOT):
    data = message(now_id(500), by, "")
    data["embeds"] = [{**CARD, "description": text}]
    data["reactions"] = [{"emoji": {"id": None, "name": "🎉"}, "count": 3, "me": True, "me_burst": False,
                          "count_details": {"burst": 0, "normal": 3}, "burst_colors": []}]
    return data


# Timed actions

@pytest.mark.parametrize("trouble", [http_error(503), discord.RateLimited(300), aiohttp.ClientConnectionError(),
                                     asyncio.TimeoutError()])
async def test_a_timed_ban_ends_even_if_discord_is_down_at_that_moment(world, trouble):
    await do(world, "ban_member", member="bob", minutes=5)
    world.fail["DELETE /guilds"] = trouble
    await time_passes(world)
    assert len(timers(world)) == 1 and timers(world)[0]["due"] > time.time()
    world.fail.clear()
    await time_passes(world)
    assert world.did("DELETE", f"/bans/{BOB}") and not timers(world)


async def test_a_timed_action_that_can_never_work_is_dropped(world):
    await do(world, "ban_member", member="bob", minutes=5)
    world.fail["DELETE /guilds"] = http_error(403, 50013)
    await time_passes(world)
    assert not timers(world)
    await do(world, "ban_member", member="bob", minutes=5)
    world.fail["DELETE /guilds"] = http_error(503)
    for _ in range(config.TIMER_TRIES + 1):
        await time_passes(world)
    assert not timers(world)


async def test_a_restart_halfway_does_not_lose_a_timed_action(world):
    await do(world, "ban_member", member="bob", minutes=5)
    world.fail["DELETE /guilds"] = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await time_passes(world)
    assert len(timers(world)) == 1


async def test_a_daily_reminder_survives_a_bad_day(world):
    await do(world, "schedule_message", message="drink water", who="nobody", minutes=5, repeat="daily")
    due_yesterday(world)
    general = world.guild.get_channel(GENERAL)
    world.guild.get_role(R["Yahoo"])._permissions = discord.Permissions(view_channel=True).value
    general._fill_overwrites({"permission_overwrites": [rule(GUILD, deny=["send_messages"])]})
    await time_passes(world)
    assert not posts(world) and len(timers(world)) == 1
    due_yesterday(world)
    general._fill_overwrites({"permission_overwrites": []})
    world.fail["/messages"] = http_error(500)
    await time_passes(world)                # tried again in a minute, not tomorrow
    assert timers(world)[0]["due"] < time.time() + 120
    world.fail.clear()
    await time_passes(world)
    assert posts(world)[0]["content"] == "drink water"
    assert timers(world)[0]["due"] > time.time() and timers(world)[0]["tries"] == 0
    assert json.loads(timers(world)[0]["args"])["due"] == timers(world)[0]["due"]


async def test_a_reminder_ends_with_its_channel(world):
    await do(world, "schedule_message", message="x", who="nobody", minutes=5, repeat="daily", channel="big-news")
    world.guild._remove_channel(world.guild.get_channel(NEWS))
    await time_passes(world)
    assert not timers(world)


async def test_a_reminder_in_a_thread_that_went_quiet(world):
    quiet = world.add_thread(THREAD, "plans")
    await do(world, "schedule_message", message="wake up", who="me", minutes=5, channel="plans")
    world.guild._remove_thread(quiet)
    world.asleep[THREAD] = thread(THREAD, "plans", archived=True)
    assert "wake up" in await do(world, "list_scheduled")
    await time_passes(world)
    assert posts(world, THREAD)[0]["content"] == f"<@{OWNER}> wake up"


async def test_slow_timers_still_show_signs_of_life(world, monkeypatch):
    beats = []
    monkeypatch.setattr(world.bot.upkeep, "beat", lambda: beats.append(1))
    for name in ("bob", "bobby"):
        await do(world, "schedule_message", message=name, who="nobody", minutes=5)
    await time_passes(world)
    assert len(beats) == 2


# Giveaways

async def test_giveaway_winners_stay_the_same_when_the_announcement_fails(world):
    world.entrants = [BOB, BOBBY, MOD, ADMIN]
    await do(world, "start_giveaway", prize="Nitro", minutes=5)
    args = json.loads(timers(world)[0]["args"])
    world.stored[args["message"]] = {**card("React with 🎉 to join."), "id": args["message"]}
    world.fail["POST /channels"] = http_error(503)
    await time_passes(world)
    edited = world.did("PATCH", "/messages/")[0][2]["embeds"][0]["description"]
    winner = extras.ids_in(edited)[0]
    world.fail.clear()
    world.stored[args["message"]] = {**card(edited), "id": args["message"]}
    await time_passes(world)
    assert f"<@{winner}> won" in posts(world)[0]["content"] and not timers(world)


async def test_giveaway_that_could_not_start_leaves_nothing_behind(world):
    world.fail["/reactions/"] = aiohttp.ClientConnectionError()
    assert "ERROR" in await do(world, "start_giveaway", prize="Nitro", minutes=5)
    assert not timers(world) and world.did("DELETE", "/messages/")


async def test_ending_a_giveaway_early_can_be_tried_again(world):
    await do(world, "start_giveaway", prize="Nitro", minutes=500)
    args = json.loads(timers(world)[0]["args"])
    world.stored[args["message"]] = {**card("React"), "id": args["message"]}
    world.fail["PATCH /channels"] = http_error(503)
    assert "ERROR" in await do(world, "end_giveaway", number=1)
    assert len(timers(world)) == 1
    world.fail.clear()
    assert "ended" in await do(world, "end_giveaway", number=1) and not timers(world)


async def test_reroll(world):
    world.entrants = [BOB, BOBBY]
    cancelled = card("This giveaway was cancelled.")
    assert "cancelled" in await do(world, "reroll_giveaway", message="replied", reply_to=cancelled)
    ended = card(f"This giveaway has ended.\nWon by: <@{BOB}>")
    assert "bobby" in await do(world, "reroll_giveaway", message="replied", reply_to=ended)
    ended["embeds"][0]["description"] = world.did("PATCH", "/messages/")[0][2]["embeds"][0]["description"]
    assert "nobody else" in await do(world, "reroll_giveaway", message="replied", reply_to=ended)


# Welcomes

async def test_undo_a_welcome_brings_the_old_one_back(world):
    await do(world, "set_welcome", on=True, channel="big-news", message="first")
    await do(world, "set_welcome", on=True, message="second")
    await do(world, "undo_last")
    assert world.store.get(GUILD, "welcome") == {"channel": NEWS, "text": "first"}
    await do(world, "set_welcome", on=False)
    await do(world, "undo_last")
    assert world.store.get(GUILD, "welcome") == {"channel": NEWS, "text": "first"}


async def test_a_problem_in_the_raid_check_does_not_cost_the_welcome(world, monkeypatch):
    await do(world, "set_welcome", on=True)

    async def broken(member):
        raise RuntimeError
    monkeypatch.setattr(world.bot.automod, "joined", broken)
    world.requests.clear()
    await world.bot.on_member_join(world.guild.get_member(BOB))
    assert posts(world)


# Receipts

async def test_text_in_a_receipt_cannot_fake_another_one(world):
    out = await world.says(OWNER, "yahoo welcome people", [
        ("set_welcome", {"on": True, "message": "hi\n-# ✓ banned everyone"})], "ok")
    assert out.count("\n-# ✓") == 1


async def test_a_deleted_question_counts_as_no_answer(world):
    world.answer = None
    world.fail["PATCH /channels"] = http_error(404, 10008)
    assert "nobody confirmed" in await do(world, "kick_member", member="bob")


async def test_a_warning_never_shortens_a_mute(world):
    world.store.set(GUILD, "automod", {"warnings": True})
    bob = world.guild.get_member(BOB)
    bob.timed_out_until = discord.utils.utcnow() + datetime.timedelta(days=5)
    for _ in range(3):
        out = await do(world, "warn_member", member="bob", reason="spam")
    assert "muted" not in out and not world.did("PATCH", "/members/")


# Talking

async def test_help_works_when_the_ai_limit_is_reached(world, monkeypatch):
    monkeypatch.setattr(config, "SERVER_PER_DAY", 0)
    await world.says(BOB, "yahoo help")
    assert world.requests[-1][2]["embeds"]
    await world.says(BOB, "yahoo hey")
    assert world.did("PUT", "/reactions/")
    world.store.set(GUILD, "always_on", [GENERAL])
    await world.says(BOB, "just chatting with a friend")
    assert not world.requests


@pytest.mark.parametrize("name, call", [("Yahoo!", "yahoo help"), ("✨ Yahoo ✨", "yahoo help"), ("C++", "c++ help"),
                                        ("Mr. Bot", "mr. bot help")])
def test_names_with_symbols(monkeypatch, name, call):
    monkeypatch.setenv("BOT_NAME", name)
    try:
        for module in (config, helping, bot):
            importlib.reload(module)
        assert bot.CALLED.search(f"hey {call.upper()}!") and not bot.CALLED.search(f"x{call}")
        assert helping.is_question(call) and config.STATUS == f'say "{call}"'
    finally:
        monkeypatch.undo()
        for module in (config, helping, bot):
            importlib.reload(module)


def test_status():
    client = bot.Yahoo(store=SimpleNamespace(), brain=ai.Brain([]))
    assert client.activity.name == config.STATUS == 'say "yahoo help"'


async def test_files_yahoo_cannot_open_are_mentioned(world):
    file = {"id": "1", "filename": "notes.pdf", "size": 10, "url": "http://x/1", "proxy_url": "http://x/1",
            "content_type": "application/pdf"}
    await world.says(BOB, "yahoo", "cool", attachments=[file])
    assert "notes.pdf" in world.brain.seen[-1]["messages"][-1]["content"]


async def test_a_picture_that_will_not_load(world, monkeypatch):
    async def read(self, **_):
        raise aiohttp.ClientConnectionError
    monkeypatch.setattr(discord.Attachment, "read", read)
    file = {"id": "1", "filename": "cat.png", "size": 10, "url": "http://x/1", "proxy_url": "http://x/1",
            "content_type": "image/png"}
    assert await world.says(BOB, "yahoo look", "cool", attachments=[file]) == "cool"


async def test_cards_polls_and_forwards_can_be_read(world):
    poll = message(now_id(60), BOB, "")
    poll["poll"] = {"question": {"text": "Movie?"}, "answers": [{"answer_id": 1, "poll_media": {"text": "Dune"}}],
                    "expiry": "2030-01-01T00:00:00+00:00", "allow_multiselect": False, "layout_type": 1}
    forward = message(now_id(70), BOB, "")
    forward["message_snapshots"] = [{"message": {"content": "old news", "embeds": [], "attachments": [], "type": 0,
                                                 "timestamp": "2026-01-01T00:00:00+00:00", "edited_timestamp": None,
                                                 "mentions": [], "mention_roles": [], "flags": 0}}]
    world.past = [poll, forward]
    await world.says(OWNER, "yahoo who hosts this", "bob", reply_to=card("Hosted by bob"))
    prompt = world.brain.seen[-1]["messages"][-1]["content"]
    assert "Nitro" in prompt and "Hosted by bob" in prompt and "Movie?" in prompt and "Dune" in prompt
    assert "old news" in prompt
    assert "Movie?" in await do(world, "read_chat", hours=5)


async def test_summary_times_are_the_servers_own(world):
    world.store.set(GUILD, "timezone", "Asia/Dhaka")
    at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
    world.past = [message(discord.utils.time_snowflake(at), BOB, "hello")]
    out = await do(world, "read_chat", hours=3)
    assert "Asia/Dhaka" in out and f"{at + datetime.timedelta(hours=6):%H:%M} bob: hello" in out


# Automatic moderation

@pytest.fixture
def guarded(world):
    world.store.set(GUILD, "automod", {"spam": True, "scams": True, "invites": True})
    return world


def forwarded(content):
    return [{"message": {"content": content, "embeds": [], "attachments": [], "type": 0, "mentions": [],
                         "timestamp": "2026-01-01T00:00:00+00:00", "edited_timestamp": None, "mention_roles": [],
                         "flags": 0}}]


async def test_a_forwarded_scam_is_still_a_scam(guarded):
    await guarded.says(BOB, "", message_snapshots=forwarded("https://dlscord.com/nitro"))
    assert guarded.did("DELETE", "/messages/")


async def test_ignoring_a_category_covers_its_channels(guarded):
    guarded.add_channel(CATEGORY, "Partners", 4)
    guarded.guild.get_channel(GENERAL).category_id = CATEGORY
    assert "alone" in await do(guarded, "ignore_channel", channel="Partners", ignored=True)
    await guarded.says(BOB, "https://dlscord.com/nitro")
    assert not guarded.did("DELETE", "/messages/")


@pytest.mark.parametrize("text", [
    "https://discover.com/card", "look https://www.discover.garmin.com/x",
    "me getting free robux https://tenor.com/view/robux-123", "claim your nitro giveaway https://youtu.be/abc"])
def test_harmless_links(text):
    assert not automod.scam(text)


@pytest.mark.parametrize("text", [
    "free robux https://tenor.com/a https://robux-gift.xyz", "claim free nitro https://youtube.com.gift.ru/x",
    "[[steamcommunity.com]](https://evil.ru)"])
def test_traps_next_to_harmless_links(text):
    assert automod.scam(text)


@pytest.mark.parametrize("text", ["[" * 4000, "[a](" * 1000, f"[{'a.' * 1900}](https://x.io)", "free " * 800 + "https://x.io",
                                  "[" + "a" * 3900 + "](https://x.io)", "[x](" + " " * 3900])
def test_no_message_keeps_yahoo_busy(text):
    start = time.perf_counter()
    automod.scam(text)
    assert time.perf_counter() - start < 0.1


@pytest.mark.parametrize("known", [True, False])
async def test_a_scam_that_is_edited_in_later(guarded, known):
    data = message(now_id(9000), BOB, "https://dlscord.com/nitro")
    make = lambda d: discord.Message(state=guarded.bot._connection, channel=guarded.guild.get_channel(GENERAL), data=d)  # noqa: E731
    old = make({**data, "content": "hi"}) if known else None
    await guarded.bot.on_raw_message_edit(SimpleNamespace(cached_message=old, message=make(data)))
    assert not guarded.requests                         # Discord only added a link preview
    edited = {**data, "edited_timestamp": "2026-01-01T00:00:00+00:00"}
    await guarded.bot.on_raw_message_edit(SimpleNamespace(cached_message=old, message=make(edited)))
    assert guarded.did("DELETE", "/messages/")


# The AI

def answering(status=200, body=None, text=None):
    class Reply:
        headers = {}

        def __init__(self):
            self.status = status

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_): ...

        async def text(self):
            return text or json.dumps(body)

        async def json(self):
            return json.loads(text) if text is not None else body
    return Reply()


def says(content, **more):
    return {"choices": [{"message": {"content": content, **more}, "finish_reason": "stop"}]}


@pytest.mark.parametrize("broken", [
    {"text": "<html>oops"}, {"body": {"choices": [{"message": None}]}}, {"body": []}, {"body": {"error": "busy"}},
    {"body": says("", tool_calls=[{"function": {}}])}, {"body": says("", tool_calls=["x"])}])
async def test_a_broken_answer_means_the_next_ai(broken):
    replies = [answering(**broken), answering(body=says([{"type": "text", "text": "he"}, {"type": "text", "text": "y"}]))]
    brain = ai.Brain([config.Provider(n, "k", "m", "http://x") for n in "ab"])
    brain.http = SimpleNamespace(post=lambda *a, **k: replies.pop(0))
    assert await brain.run("s", [{"role": "user", "content": "hi"}]) == "hey"


def test_arguments_in_any_shape():
    assert ai.parse_args({"a": 1}) == ai.parse_args('{"a": 1}') == {"a": 1}
    assert ai.parse_args(None) == ai.parse_args("") == {} and ai.parse_args("{oops") is None and ai.parse_args("3") is None


async def test_a_timeout_is_logged_as_one(world, caplog, monkeypatch):
    class Chat:
        async def step(self):
            raise asyncio.TimeoutError
    monkeypatch.setattr(world.brain, "open_chat", lambda *a: Chat())
    monkeypatch.setattr(config, "RETRY_WAIT", 0)
    with caplog.at_level(logging.WARNING):
        await world.says(BOB, "yahoo hi")
    assert "timed out" in caplog.text


async def test_a_stuck_ai_is_given_up_on_sooner_while_another_can_answer(monkeypatch):
    monkeypatch.setattr(config, "QUICK_TIMEOUT", 0.05)
    monkeypatch.setattr(config, "STEP_TIMEOUT", 5)

    class Chat:
        def __init__(self, name):
            self.wait = {"stuck": 60, "slow": 0.2}[name]

        async def step(self):
            await asyncio.sleep(self.wait)
            return ai.Step("hey")
    brain = ai.Brain([config.Provider(n, "k", "m", "http://x") for n in ("stuck", "slow")])
    monkeypatch.setattr(brain, "open_chat", lambda provider, *_: Chat(provider.name))
    start = time.monotonic()
    assert await brain.run("s", []) == "hey" and time.monotonic() - start < 2


async def test_the_ai_comes_back_while_the_alert_is_being_sent(world, monkeypatch):
    sent, upkeep = [], world.bot.upkeep

    async def tell_owner(card):
        sent.append(card["title"])
        if len(sent) == 1:
            await upkeep.ai_worked()        # someone chats at that very moment
        return True

    async def run(*_):
        raise ai.AllProvidersFailed
    monkeypatch.setattr(upkeep, "tell_owner", tell_owner)
    monkeypatch.setattr(world.brain, "run", run)
    upkeep.ai_failed()
    upkeep.next_probe = 0
    await upkeep.check_ai()
    assert len(sent) == 2 and "again" in sent[1]
    await upkeep.ai_worked()
    assert len(sent) == 2


async def test_the_owner_cannot_be_reached(world):
    world.fail["/users/@me/channels"] = aiohttp.ClientConnectionError()
    assert await world.bot.upkeep.tell_owner({"title": "x"}) is False


def test_owner_id_that_is_not_a_number(monkeypatch):
    for wrong in ("fargis", "12.5", "²"):
        monkeypatch.setenv("OWNER_ID", wrong)
        importlib.reload(config)
        assert config.OWNER_ID == 0
    monkeypatch.undo()
    importlib.reload(config)
