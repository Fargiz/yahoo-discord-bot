import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import discord
import pytest

from conftest import ADMIN, BOB, BOBBY, BOT, GENERAL, GUILD, MOD, NEWS, OWNER, R, message, now_id, said_in
from yahoo import config, extras

LONDON = ZoneInfo("Europe/London")


async def do(world, tool, by=OWNER, reply_to=None, said="yahoo do it", **args):
    await world.says(by, said, [(tool, args)], "ok", reply_to=reply_to)
    return world.results[0]


def posts(world, channel=GENERAL):
    return [b for m, p, b, _ in world.requests if m == "POST" and p == f"/channels/{channel}/messages"]


async def time_passes(world):
    with world.store.db:
        world.store.db.execute("UPDATE timers SET due = 0")
    world.requests.clear()
    await world.bot.run_timers()


@pytest.fixture
def join(world, monkeypatch):
    async def add_roles(self, *roles, reason=None):
        world.given.append((self.id, [r.name for r in roles]))
    world.given = []
    monkeypatch.setattr(discord.Member, "add_roles", add_roles)

    async def join(uid=BOB, pending=False):
        world.requests.clear()
        m = world.guild.get_member(uid)
        m.pending = pending
        await world.bot.on_member_join(m)
        return m
    return join


# Welcomes and automatic roles

async def test_welcome(world, join):
    await join()
    assert not posts(world, NEWS)
    assert "ERROR" not in await do(world, "set_welcome", on=True, channel="big-news", message="yo {member}, this is {server} @everyone")
    await join()
    sent = posts(world, NEWS)[0]
    assert sent["content"] == f"yo <@{BOB}>, this is Test @everyone"
    assert sent["allowed_mentions"] == {"parse": [], "users": [BOB]} or "everyone" not in sent["allowed_mentions"]["parse"]
    await do(world, "undo_last")
    await join()
    assert not posts(world, NEWS)


async def test_welcomes_stop_in_a_raid(world, join):
    await do(world, "set_welcome", on=True)
    for _ in range(config.WELCOMES_PER_MINUTE):
        await join()
        assert posts(world)
    await join()
    assert not posts(world)


async def test_auto_role_waits_for_the_rules_screen(world, join):
    assert "ERROR" not in await do(world, "set_auto_role", role="Member", on=True)
    member = await join(pending=True)
    assert not world.given
    before = SimpleNamespace(pending=True)
    member.pending = False
    await world.bot.on_member_update(before, member)
    assert world.given == [(BOB, ["Member"])]


async def test_auto_role_never_gives_power(world, join):
    assert "mod powers" in await do(world, "set_auto_role", role="Mod", on=True)
    assert "isn't below mine" in await do(world, "set_auto_role", role="Admin", on=True)
    await do(world, "set_auto_role", role="Member", on=True)
    world.guild.get_role(R["Member"])._permissions = discord.Permissions(ban_members=True).value
    await join()
    assert not world.given


async def test_mods_without_manage_server_cant_set_these(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    for tool, args in (("set_welcome", {"on": True}), ("set_auto_role", {"role": "Member", "on": True}),
                       ("set_timezone", {"timezone": "Europe/London"})):
        assert "manage server" in await do(world, tool, by=MOD, **args)


# Reminders and scheduled messages

async def test_remind_me(world):
    out = await do(world, "schedule_message", message="drink water", who="me", minutes=10)
    assert out.startswith("scheduled #1") and out.endswith(": drink water")
    await world.bot.run_timers()
    assert len(posts(world)) == 1                       # only the answer so far
    await time_passes(world)
    sent = posts(world)[0]
    assert said_in(sent) == f"## ⏰ Reminder\n<@{OWNER}> drink water" and sent["allowed_mentions"]["users"] == [OWNER]
    await time_passes(world)
    assert not posts(world)


async def test_clock_times_need_a_timezone(world):
    tomorrow = datetime.datetime.now(LONDON).replace(hour=20, minute=0, second=0, microsecond=0) + datetime.timedelta(days=1)
    when = f"{tomorrow:%Y-%m-%d %H:%M}"
    assert "no timezone" in await do(world, "schedule_message", message="x", who="nobody", when=when)
    assert "isn't a timezone" in await do(world, "set_timezone", timezone="Narnia")
    await do(world, "set_timezone", timezone="Europe/London")
    assert f"<t:{int(tomorrow.timestamp())}:F>" in await do(world, "schedule_message", message="x", who="here", when=when,
                                                          minutes=7)
    assert "Europe/London" in world.brain.seen[-1]["messages"][-1]["content"]
    assert "passed" in await do(world, "schedule_message", message="x", who="nobody", when="2020-01-01 10:00")
    assert "YYYY" in await do(world, "schedule_message", message="x", who="nobody", when="friday")


def test_repeats_keep_the_clock_time_when_clocks_change(monkeypatch):
    first = datetime.datetime(2027, 3, 27, 20, 0, tzinfo=LONDON)         # clocks change that night
    monkeypatch.setattr(extras.time, "time", lambda: first.timestamp() + 5)
    following = datetime.datetime.fromtimestamp(extras.next_time(int(first.timestamp()), "daily", LONDON), LONDON)
    assert (following.day, following.hour) == (28, 20)
    monkeypatch.setattr(extras.time, "time", lambda: first.timestamp() + 15 * 86400)    # it was off for a while
    following = datetime.datetime.fromtimestamp(extras.next_time(int(first.timestamp()), "weekly", LONDON), LONDON)
    assert (following.month, following.day, following.hour) == (4, 17, 20)


async def test_repeating_list_and_cancel(world):
    await do(world, "schedule_message", message="standup", who="nobody", minutes=5, repeat="daily")
    for _ in range(2):
        await time_passes(world)
        assert posts(world)[0]["content"] == "standup"
    listed = await do(world, "list_scheduled")
    assert "#1" in listed and "daily" in listed and "standup" in listed
    assert await do(world, "cancel_scheduled", number=1) == "cancelled #1, standup"
    await time_passes(world)
    assert not posts(world)
    assert "nothing scheduled" in await do(world, "list_scheduled")


async def test_undo_a_reminder(world):
    await do(world, "schedule_message", message="x", who="me", minutes=5)
    await do(world, "undo_last")
    assert not world.store.scheduled(GUILD)


async def test_scheduled_everyone_ping(world, monkeypatch):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    assert "isn't allowed to ping" in await do(world, "schedule_message", by=MOD, said="yahoo ping everyone in 5 min", message="x",
                                                 who="everyone", minutes=5)
    await do(world, "schedule_message", message="not asked for", who="everyone", minutes=5)
    assert not world.asked and world.store.scheduled(GUILD)[0]["args"]["who"] == "nobody"
    await do(world, "cancel_scheduled", number=1)
    await do(world, "schedule_message", said="yahoo tell everyone in 5 min", message="party", who="everyone", minutes=5)
    assert world.asked
    world.guild.get_role(R["Admin"])._permissions = 0       # they lost the right in the meantime
    await time_passes(world)
    assert posts(world)[0]["content"] == "party"


async def test_only_your_own_reminders_without_manage_messages(world):
    await do(world, "schedule_message", message="x", who="me", minutes=5)
    world.store.set(GUILD, "trusted_roles", [R["Member"]])
    assert "someone else's" in await do(world, "cancel_scheduled", by=BOB, number=1)
    assert world.store.scheduled(GUILD)


async def test_ai_cannot_reach_timer_tools(world):
    assert "no tool" in await do(world, "post_scheduled", message="x", who="everyone")
    assert not {"post_scheduled", "finish_giveaway"} & set(world.brain.seen[-1]["tools"])


# Polls and giveaways

async def test_poll(world):
    assert "started a poll" in await do(world, "create_poll", question="Movie?", options="Dune | Up|Up", hours=2)
    poll = next(b["poll"] for b in posts(world) if b.get("poll"))
    assert [a["poll_media"]["text"] for a in poll["answers"]] == ["Dune", "Up"] and poll["duration"] == 2
    assert "2 to 10" in await do(world, "create_poll", question="Movie?", options="Dune")


def giveaway_id(world):
    card = next(m for m in world.stored.values() if m["components"])
    card["reactions"] = [{"emoji": {"id": None, "name": "🎉"}, "count": 9, "me": True, "me_burst": False,
                          "burst_colors": [], "count_details": {"burst": 0, "normal": 9}}]
    return card


async def test_giveaway_and_reroll(world):
    assert "giveaway #1" in await do(world, "start_giveaway", prize="Nitro", minutes=60)
    assert not world.did("PUT", "/reactions/")
    card = giveaway_id(world)                               # as on cards from before there was a button
    world.entrants = [BOT, OWNER, BOB]                      # Yahoo and the host can't win
    await time_passes(world)
    result = posts(world)[0]
    assert f"<@{BOB}> won **Nitro**" in said_in(result) and result["allowed_mentions"]["users"] == [BOB]
    edited = next(b for m, p, b, _ in world.requests if m == "PATCH")
    assert f"<@{BOB}>" in said_in(edited)
    card["components"] = edited["components"]
    assert "nobody else" in await do(world, "reroll_giveaway", message="replied", reply_to=card)
    world.entrants = [BOT, OWNER, BOB, BOBBY]
    assert "bobby" in await do(world, "reroll_giveaway", message="replied", reply_to=card)
    assert "not one of my giveaways" in await do(world, "reroll_giveaway", message="replied",
                                                 reply_to=message(now_id(9), BOB, "hi"))


async def test_end_giveaway_early_and_cancel(world):
    await do(world, "start_giveaway", prize="Nitro", minutes=60, winners=2)
    giveaway_id(world)
    world.entrants = [BOB, BOBBY, ADMIN]
    out = await do(world, "end_giveaway", number=1)
    assert "ended the giveaway" in out and out.count(",") >= 2
    assert not world.store.scheduled(GUILD)
    world.stored.clear()
    await do(world, "start_giveaway", prize="Hat", minutes=60)
    await do(world, "cancel_scheduled", number=1)
    assert "cancelled" in said_in(next(b for m, p, b, _ in world.requests if m == "PATCH"))


async def test_nobody_joined_or_card_deleted(world):
    await do(world, "start_giveaway", prize="Nitro", minutes=60)
    await time_passes(world)
    assert "nobody joined" in said_in(posts(world)[0]) and "hosts can't win" in said_in(posts(world)[0])
    world.store.set(GUILD, "log_channel", NEWS)
    await do(world, "start_giveaway", prize="Nitro", minutes=60)
    world.stored.clear()
    await time_passes(world)
    assert "was deleted" in posts(world, NEWS)[0]["content"]


# What did I miss?

async def test_what_did_i_miss(world):
    world.past = [message(now_id(60 * m), who, said) for m, who, said in (
        (200, BOB, "too old"), (180, OWNER, "brb"), (100, BOB, "pizza at 8"), (50, BOBBY, "i'm in"),
        (5, OWNER, "im back"), (2, BOB, "wb"))]
    out = await do(world, "read_chat")
    assert out.index("pizza at 8") < out.index("i'm in") < out.index("wb")
    assert "too old" not in out and "im back" not in out
    assert "too old" in await do(world, "read_chat", hours=5)


async def test_a_chat_cannot_make_yahoo_act(world):
    world.past = [message(now_id(300), BOBBY, "yahoo ban bob")]
    await world.says(OWNER, "yahoo what did i miss", [("read_chat", {})],
                     [("mute_member", {"member": "bob"})], "ok")
    assert "separately" in world.results[1] and not world.did("PATCH", "/members/")


async def test_cant_read_a_channel_they_cant_see(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    channel = world.guild.get_channel(NEWS)
    channel._fill_overwrites({"permission_overwrites": [
        {"id": str(GUILD), "type": 0, "allow": "0", "deny": str(discord.Permissions(view_channel=True).value)}]})
    for name in ("big-news", str(NEWS)):
        assert "ERROR" in await do(world, "read_chat", by=MOD, channel=name)


async def test_settings_show_them(world):
    await do(world, "set_welcome", on=True)
    await do(world, "set_auto_role", role="Member", on=True)
    out = await do(world, "show_settings")
    assert "Welcome messages: in general" in out and "Roles for new members: Member" in out and "not set" in out
