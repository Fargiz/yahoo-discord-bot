import asyncio

import discord
import pytest

from conftest import BOB, BOT, GENERAL, GUILD, message, now_id, rule, said_in
from test_extras import do, posts
from test_reports import LOGS, bad_one, staffed  # noqa: F401
from yahoo import config

SECRET = 3 * 10**17 + 60


@pytest.fixture
def logged(staffed, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "CHAT_LOG_SECONDS", 0)
    staffed.store.set(GUILD, "chat_log", True)
    return staffed


def saw(world, uid=BOB, content="hello", cid=GENERAL):
    return discord.Message(state=world.bot._connection, channel=world.guild.get_channel_or_thread(cid),
                           data=message(now_id(bump=world.guild.id % 7), uid, content, cid=cid))


async def card(world):
    await asyncio.sleep(0.01)
    return [said_in(b) for b in posts(world, LOGS)]


async def deleted(world, *messages):
    gone = discord.RawBulkMessageDeleteEvent({"ids": [m.id for m in messages], "channel_id": GENERAL, "guild_id": GUILD})
    gone.cached_messages = list(messages)
    await world.bot.on_raw_bulk_message_delete(gone)
    return await card(world)


async def test_a_deleted_message(logged):
    said = await deleted(logged, saw(logged, content="**buy** this\n\n@everyone"))
    assert len(said) == 1 and "**Deleted**" in said[0] and f"<@{BOB}> (bob) in <#{GENERAL}>" in said[0]
    assert "> \\*\\*buy\\*\\* this\n> @" in said[0]


async def test_many_at_once_make_one_card(logged):
    said = await deleted(logged, *[saw(logged, content=f"n{n}") for n in range(30)])
    assert len(said) == 1 and said[0].count("**Deleted**") == 8 and "And 22 more" in said[0]


async def test_long_messages_are_cut(logged):
    said = (await deleted(logged, *[saw(logged, content="word\n" * 700) for _ in range(9)]))[0]
    assert len(said) <= 4000 and "> ..." in said


async def test_what_stays_out(logged):
    logged.add_channel(SECRET, "staff", rules=[rule(GUILD, deny=["view_channel"])])
    thread = logged.add_thread(999, "ticket", kind=12)
    by_a_bot = saw(logged, BOT)
    by_a_bot.author._user.bot = True
    assert not await deleted(logged, saw(logged, cid=SECRET), by_a_bot, saw(logged, cid=thread.id))
    logged.store.set(GUILD, "chat_log", False)
    assert not await deleted(logged, saw(logged))


async def test_nothing_in_a_log_that_became_public(logged):
    logged.add_channel(LOGS, "mod-log")
    assert not await deleted(logged, saw(logged))


async def test_a_report_does_not_show_up_as_deleted(logged):
    ask = {}
    known = logged.bot.reports.handle

    async def handle(msg, mod):
        ask["message"] = msg
        await known(msg, mod)
    logged.bot.reports.handle = handle
    await logged.says(BOB, "yahoo report this", reply_to=bad_one(logged))
    before = len(await card(logged))
    assert len(await deleted(logged, ask["message"])) == before


async def test_an_edit(logged):
    before, after = saw(logged, content="old words"), saw(logged, content="new words")
    logged.bot.chatlog.edited(before, after)
    logged.bot.chatlog.edited(None, after)          # from before the restart
    said = await card(logged)
    assert len(said) == 1 and said[0].count("**Edited**") == 1
    assert said[0].index("> old words") < said[0].index("**Now**") < said[0].index("> new words")


async def test_coming_and_going(logged):
    bob = logged.guild.get_member(BOB)
    await logged.bot.on_member_join(bob)
    await logged.bot.on_member_remove(bob)
    said = await card(logged)
    assert len(said) == 1 and "**Joined**" in said[0] and "**Gone**" in said[0]


async def test_turning_it_on(staffed):  # noqa: F811
    assert "logging deleted" in await do(staffed, "set_chat_log", on=True)
    assert "already on" in await do(staffed, "set_chat_log", on=True)
    await do(staffed, "undo_last")
    assert not staffed.store.get(GUILD, "chat_log")
    staffed.store.set(GUILD, "log_channel", GENERAL)
    assert "ordinary members can see" in await do(staffed, "set_chat_log", on=True)
    staffed.store.set(GUILD, "log_channel", None)
    assert "no log channel" in await do(staffed, "set_chat_log", on=True)
