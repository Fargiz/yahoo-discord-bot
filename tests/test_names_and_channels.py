"""Things that share a name, locking channels properly, and orders the AI gets slightly wrong."""

import datetime
from types import SimpleNamespace

import discord
import pytest

from conftest import (BOB, BOBBY, BOT, GENERAL, GUILD, MOD, MOD_PERMS, NEWS, OUTSIDER, OWNER, P, R, http_error, message,
                      now_id, rule)
from test_extras import do, time_passes
from yahoo.actions import new_positions

VOICE, CATEGORY, SECOND, FORUM = (3 * 10**17 + n for n in (11, 12, 13, 14))


def overwrites(world, *rules, channel=GENERAL):
    world.guild.get_channel(channel)._fill_overwrites({"permission_overwrites": list(rules)})


# Names

async def test_text_voice_and_category_share_a_name(world):
    """A new Discord server already has a text channel "general" and a voice channel "General"."""
    world.add_channel(VOICE, "General", 2)
    world.add_channel(CATEGORY, "General", 4)
    assert f"posted in <#{GENERAL}>" in await do(world, "send_message", message="hi", channel="general")
    await do(world, "create_channel", name="memes", category="general")
    assert next(b for m, p, b, _ in world.requests if m == "POST" and p.endswith("/channels"))["parent_id"] == CATEGORY
    world.guild._voice_states[BOB] = SimpleNamespace(channel=world.guild.get_channel(VOICE))
    assert "moved bob to General" in await do(world, "move_in_voice", member="bob", to="general")
    out = await do(world, "delete_channel", name="general")         # never guessed
    assert "several channels" in out and str(VOICE) in out and not world.asked
    assert "deleted the channel" in await do(world, "delete_channel", name=str(VOICE))


async def test_a_mention_settles_which_channel(world):
    world.add_channel(SECOND, "general")
    out = await do(world, "send_message", message="hi", channel="general")
    assert "several channels" in out and str(GENERAL) in out and str(SECOND) in out
    out = await do(world, "send_message", said=f"yahoo say hi in <#{SECOND}>", message="hi", channel="#general")
    assert f"posted in <#{SECOND}>" in out


async def test_a_mention_settles_which_role(world):
    world.add_role(5 * 10**17, "Helper", 1)
    out = await do(world, "give_role", member="bobby", role="Helper")
    assert "several roles" in out and str(R["Helper"]) in out
    await world.says(OWNER, f"yahoo give bobby <@&{R['Helper']}>", [("give_role", {"member": "bobby", "role": "Helper"})],
                     "ok", mention_roles=[str(R["Helper"])])
    assert world.did("PUT", f"/members/{BOBBY}/roles/{R['Helper']}")


async def test_a_display_name_that_is_someone_elses_username(world):
    world.guild.get_member(BOBBY).nick = "bob"
    out = await do(world, "mute_member", member="bob")
    assert "several members" in out and str(BOB) in out
    await do(world, "mute_member", member="bob", reply_to=message(now_id(50), BOB, "spam"))
    assert world.did("PATCH", f"/members/{BOB}")
    await do(world, "mute_member", member="bob", said=f"yahoo mute <@{BOBBY}>")
    assert world.did("PATCH", f"/members/{BOBBY}")


async def test_hidden_channels_are_not_named(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    world.add_channel(SECOND, "big-secret", rules=[rule(GUILD, deny=["view_channel"])])
    assert "secret" not in await do(world, "delete_messages", by=MOD, count=1, channel="big")


async def test_private_threads_stay_private(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    world.add_thread(SECOND, "staff plans", kind=12)
    world.past = [message(now_id(100), BOB, "the plan")]
    for name in ("staff plans", f"<#{SECOND}>"):
        assert "ERROR" in await do(world, "read_chat", by=MOD, channel=name)
    assert "the plan" in await do(world, "read_chat", channel="staff plans")     # she can manage threads


async def test_hash_and_spaces(world):
    world.add_channel(VOICE, "Game Night", 2)
    assert f"<#{VOICE}>" in await do(world, "send_message", message="hi", channel="#Game Night")
    assert f"<#{NEWS}>" in await do(world, "send_message", message="hi", channel="#big news")


async def test_the_kind_of_channel_can_be_part_of_the_name(world):
    world.add_channel(VOICE, "General", 2)
    world.add_channel(CATEGORY, "General", 4)
    world.guild._voice_states[BOB] = SimpleNamespace(channel=world.guild.get_channel(VOICE))
    for name in ("general voice", "General voice channel", "general vc"):
        assert "moved bob to General" in await do(world, "move_in_voice", member="bob", to=name)
    for name, found in (("general channel", GENERAL), ("general text channel", GENERAL), ("big news channel", NEWS)):
        assert f"posted in <#{found}>" in await do(world, "send_message", message="hi", channel=name)
    await do(world, "create_channel", name="x", category="general category")
    assert world.did("POST", "/channels")[0][2]["parent_id"] == CATEGORY
    world.add_channel(SECOND, "general-voice-chat")
    assert f"posted in <#{SECOND}>" in await do(world, "send_message", message="hi", channel="general voice")


async def test_writing_in_a_thread_has_its_own_permission(world):
    world.add_thread(SECOND, "plans")
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    assert "send messages in threads" in await do(world, "send_message", by=MOD, message="hi", channel="plans")


# Locking

@pytest.fixture
def members_only(world):
    """A server where people can only type once they have the Member role."""
    overwrites(world, rule(GUILD, deny=["send_messages"]), rule(R["Member"], allow=["send_messages"]),
               rule(R["Mod"], allow=["send_messages"]))
    return world


async def test_lock_stops_roles_that_may_type(members_only):
    channel = members_only.guild.get_channel(GENERAL)
    before, bob, mia = channel.overwrites, members_only.guild.get_member(BOB), members_only.guild.get_member(MOD)
    assert "isn't locked" in await do(members_only, "unlock_channel") and channel.overwrites == before
    assert "locked" in await do(members_only, "lock_channel", minutes=30)
    assert not channel.permissions_for(bob).send_messages and channel.permissions_for(mia).send_messages
    assert "already locked" in await do(members_only, "lock_channel")
    await time_passes(members_only)
    assert channel.permissions_for(bob).send_messages and channel.overwrites == before


async def test_lock_says_who_it_could_not_stop(members_only):
    members_only.fail[f"/permissions/{R['Member']}"] = http_error(403, 50001)
    assert "couldn't stop Member" in await do(members_only, "lock_channel")


async def test_lock_covers_threads_and_joining_voice(world):
    can = {"send_messages": True, "send_messages_in_threads": True, "create_public_threads": True, "connect": True}
    world.guild.default_role._permissions = P(view_channel=True, **can).value
    text, voice, bob = world.guild.get_channel(GENERAL), world.add_channel(VOICE, "Lounge", 2), world.guild.get_member(BOB)
    await do(world, "lock_channel")
    have = text.permissions_for(bob)
    assert not (have.send_messages or have.send_messages_in_threads or have.create_public_threads)
    await do(world, "lock_channel", channel="Lounge")
    assert not voice.permissions_for(bob).connect
    for name in ("general", "Lounge"):
        assert "unlocked" in await do(world, "unlock_channel", channel=name)
    assert voice.permissions_for(bob).connect and not voice.overwrites and not text.overwrites


async def test_yahoo_can_still_talk_in_a_channel_it_locked(world):
    world.guild.get_role(R["Yahoo"])._permissions = P(
        manage_channels=True, manage_roles=True, view_channel=True, send_messages=True).value
    channel = world.guild.get_channel(GENERAL)
    await do(world, "lock_channel")
    assert channel.permissions_for(world.guild.me).send_messages
    await do(world, "unlock_channel")
    assert not channel.overwrites           # nothing left behind, so it still follows its category
    assert world.did("DELETE", "/permissions/")[-1][1].endswith(str(BOT))       # last, or it couldn't restore the rest


async def test_locking_a_category_tells_what_stays_open(world):
    world.add_channel(CATEGORY, "Community", 4)
    world.add_channel(SECOND, "chat", parent=CATEGORY)
    world.add_channel(VOICE, "vip", 2, parent=CATEGORY, rules=[rule(R["Member"], allow=["send_messages"])])
    assert "except 1 channel with its own permissions" in await do(world, "lock_channel", channel="Community")


async def test_unlocking_a_lock_from_an_older_version(world):
    overwrites(world, rule(GUILD, deny=["send_messages"]))
    world.store.set(GUILD, f"unlock:{GENERAL}", True)
    await do(world, "unlock_channel")
    assert world.guild.get_channel(GENERAL).overwrites_for(world.guild.default_role).send_messages is True


# Channels and roles

async def test_slowmode_goes_back_to_normal_after_two_timed_changes(world):
    channel = world.guild.get_channel(GENERAL)
    await do(world, "set_slowmode", seconds=10, minutes=30)
    channel.slowmode_delay = 10             # the fake server doesn't send updates back
    await do(world, "set_slowmode", seconds=60, minutes=10)
    channel.slowmode_delay = 60
    await time_passes(world)
    assert world.did("PATCH", f"/channels/{GENERAL}")[-1][2]["rate_limit_per_user"] == 0


async def test_move_role_when_roles_share_a_position(world):
    world.add_role(9 * 10**17, "VIP", 1)        # newer than Member, so it counts as lower
    await do(world, "move_role", role="VIP", direction="above", other_role="Member")
    moved = {int(x["id"]): x["position"] for x in world.did("PATCH", "/roles")[0][2]}
    assert max(moved.values()) < world.guild.me.top_role.position        # Discord refuses anything else
    order = sorted(world.guild.roles, key=lambda r: (moved.get(r.id, r.position), -r.id))
    assert [r.name for r in order] == ["@everyone", "Member", "VIP", "Helper", "Mod", "Yahoo", "Admin"]


def test_making_room_for_a_role():
    """In a new server every role is at position 1. Seen on Discord: it lets Yahoo go up along with them."""
    class Role:
        def __init__(self, id, position):
            self.id, self.position = id, position
    yahoo, member, helper = Role(1, 1), Role(2, 1), Role(3, 1)
    assert new_positions([member, helper], [yahoo]) == {helper: 2, yahoo: 3}
    boss, far = Role(9, 2), Role(8, 7)
    assert new_positions([member, helper], [yahoo, boss, far]) == {helper: 2, yahoo: 3, boss: 4}
    yahoo.position = 5
    assert new_positions([member, helper], [yahoo, far]) == {helper: 2}


async def test_no_room_for_a_role(world):
    for name, position in (("Member", 1), ("Helper", 1), ("Yahoo", 2), ("Mod", 3), ("Admin", 4)):
        world.guild.get_role(R[name]).position = position
    move = {"role": "Helper", "direction": "above", "other_role": "Member"}
    assert await do(world, "move_role", **move) == "moved the Helper role above Member"
    moved = {int(x["id"]): x["position"] for x in world.did("PATCH", "/roles")[0][2]}
    assert moved == {R["Helper"]: 2, R["Yahoo"]: 3, R["Mod"]: 4, R["Admin"]: 5}
    world.fail["/roles"] = http_error(403, 50013, "Missing Permissions")
    assert "Drag the role" in await do(world, "move_role", **move)


async def test_pinning_has_its_own_permission(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    gold = message(now_id(50), BOB, "gold")
    assert "'pin messages'" in await do(world, "pin_message", by=MOD, message="replied", reply_to=gold)
    world.guild.get_role(R["Mod"])._permissions = P(**{**dict(MOD_PERMS), "pin_messages": True}).value
    assert "pinned" in await do(world, "pin_message", by=MOD, message="[replied]", reply_to=gold)


async def test_only_channels_that_can_be_written_in(world):
    world.add_channel(CATEGORY, "Logs", 4)
    world.add_channel(FORUM, "Ideas", 15)
    world.add_thread(SECOND, "plans")
    for tool, args in (("set_log_channel", {}), ("set_welcome", {"on": True}), ("set_always_on", {"on": True}),
                       ("schedule_message", {"message": "x", "who": "nobody", "minutes": 5})):
        for name in ("Logs", "Ideas"):
            assert "ERROR" in await do(world, tool, channel=name, **args), (tool, name)
    for tool, args in (("set_log_channel", {}), ("set_welcome", {"on": True})):
        assert "thread" in await do(world, tool, channel="plans", **args)
    await do(world, "set_always_on", on=True, channel="plans")
    assert "plans" in await do(world, "show_settings")


async def test_a_broken_log_channel_does_not_cost_the_answer(world):
    world.add_channel(CATEGORY, "Logs", 4)
    world.store.set(GUILD, "log_channel", CATEGORY)
    assert "✓ muted bob" in await world.says(OWNER, "yahoo mute bob", [("mute_member", {"member": "bob"})], "ok")


# People

async def test_ban_by_id_checks_rank_when_discord_has_to_be_asked(world, monkeypatch):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    world.guild.get_role(R["Mod"])._permissions = P(ban_members=True, view_channel=True).value
    olivia = world.guild._members.pop(OWNER)

    async def fetch_member(self, user_id, /):
        return olivia
    monkeypatch.setattr(discord.Guild, "fetch_member", fetch_member)
    assert "isn't below" in await do(world, "ban_member", by=MOD, said=f"yahoo ban {OWNER}", member=str(OWNER))
    assert not world.did("PUT", "/bans/")


async def test_a_ban_says_that_messages_were_deleted(world):
    assert "deleted their messages from the last 2 days" in await do(world, "ban_member", member="bob", delete_days=2)
    assert world.did("PUT", "/bans/")[0][2]["delete_message_seconds"] == 2 * 86400
    assert "delete" not in await do(world, "ban_member", member="bob")


async def test_unban_never_guesses(world):
    other = OUTSIDER + 50
    world.banned = {OUTSIDER: "gone", other: "zed"}
    assert "ERROR" in await do(world, "unban_user", user="@") and not world.did("DELETE", "/bans/")
    world.shown = {OUTSIDER: "Sam", other: "Sam"}
    out = await do(world, "unban_user", user="sam")
    assert str(OUTSIDER) in out and str(other) in out and not world.did("DELETE", "/bans/")
    assert "unbanned zed" in await do(world, "unban_user", user=str(other))
    assert "isn't on the ban list" in await do(world, "unban_user", user=str(OUTSIDER + 99))


async def test_undo_a_mute_puts_the_earlier_one_back(world):
    bob = world.guild.get_member(BOB)
    bob.timed_out_until = discord.utils.utcnow() + datetime.timedelta(minutes=90)
    await do(world, "mute_member", member="bob", minutes=600)
    await do(world, "undo_last")
    until = datetime.datetime.fromisoformat(world.did("PATCH", f"/members/{BOB}")[0][2]["communication_disabled_until"])
    assert 88 <= (until - discord.utils.utcnow()).total_seconds() / 60 <= 91


async def test_member_without_a_join_date(world):
    world.guild.get_member(BOB).joined_at = None
    assert "Joined: unknown" in await do(world, "member_info", member="bob")


async def test_dates_are_in_the_servers_time(world):
    assert "Joined: 2024-01-01" in await do(world, "member_info", member="bob")
    world.store.set(GUILD, "timezone", "America/New_York")
    assert "Joined: 2023-12-31" in await do(world, "member_info", member="bob")


async def test_one_everyone_ping_is_enough(world):
    await do(world, "send_message", message="@everyone party", ping="everyone")
    assert "@everyone party" in [b["content"] for m, p, b, _ in world.requests if m == "POST" and p.endswith("/messages")]


# Orders the AI gets slightly wrong

async def test_arguments_are_never_silently_dropped(world):
    out = await do(world, "ban_member", member="bob", duration="1 day")     # would have been a ban forever
    assert "duration" in out and "minutes" in out and not world.asked
    assert "ERROR" not in await do(world, "lock_channel", reason="spam")


async def test_sloppy_values(world):
    assert "for 1 hour" in await do(world, "mute_member", member="bob", minutes="60.0")
    assert "missing: member" in await do(world, "mute_member", member="  ")
    assert "replying to everything" in await do(world, "set_always_on", on="yes")
    assert "true or false" in await do(world, "set_always_on", on="maybe")
    assert "whole number" in await do(world, "mute_member", member="bob", minutes=float("inf"))
    assert "Member < Helper" in await do(world, "set_rank_ladder", roles=["Member", "Helper"])


async def test_long_rate_limits_are_reported_instead_of_waited_out(world):
    assert world.bot.http.max_ratelimit_timeout == 60
    world.fail[f"/channels/{NEWS}"] = discord.RateLimited(420)
    assert "7 min" in await do(world, "edit_channel", name="x", channel="big-news")


# Channel types that are newer than the Discord library

def in_a_new_kind_of_channel(world, uid, said):
    where = discord.PartialMessageable(state=world.bot._connection, id=SECOND, guild_id=GUILD)
    return discord.Message(state=world.bot._connection, channel=where, data=message(now_id(), uid, said, cid=SECOND))


async def test_an_unknown_kind_of_channel_says_what_is_wrong(world):
    for command in (("lock_channel", {}), ("schedule_message", {"who": "me", "message": "hi", "minutes": 5})):
        world.requests.clear()
        world.brain.script[:] = [[command], "not in here"]
        await world.bot.on_message(in_a_new_kind_of_channel(world, OWNER, "yahoo do it"))
        assert "kind of channel" in world.results[-1]
        assert world.did("POST", f"/channels/{SECOND}/messages")
    assert "nothing" in (await do(world, "list_scheduled")).lower()
    assert "locked" in await do(world, "lock_channel", channel="general")


async def test_staff_are_still_staff_in_an_unknown_kind_of_channel(world):
    world.store.set(GUILD, "automod", {"scams": True})
    for uid, removed in ((MOD, False), (BOB, True)):
        world.requests.clear()
        await world.bot.on_message(in_a_new_kind_of_channel(world, uid, "free nitro https://dlscord.com/x"))
        assert bool(world.did("DELETE", "/messages/")) is removed
