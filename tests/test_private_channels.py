"""Who can see a channel."""

import discord
import pytest

from conftest import BOB, BOBBY, BOT, GENERAL, GUILD, MOD, MOD_PERMS, NEWS, OWNER, P, R, rule, said_in
from test_extras import do

CATEGORY, SECOND = 3 * 10**17 + 12, 3 * 10**17 + 13
EVERYONE = GUILD


@pytest.fixture
def server(world):
    """Yahoo without the administrator permission, in a role of its own that belongs to the bot."""
    mine = world.guild.get_role(R["Yahoo"])
    mine.managed, mine.tags = True, discord.RoleTags({"bot_id": str(BOT)})
    mine._permissions = P.all().value & ~8
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    world.guild.get_role(R["Mod"])._permissions = (MOD_PERMS | P(manage_channels=True)).value
    return world


def seen(world, channel=GENERAL):
    """Target → whether this channel's own rules let it see the channel."""
    rules = world.guild.get_channel(channel)._overwrites
    return {o.id: discord.PermissionOverwrite.from_pair(P(o.allow), P(o.deny)).view_channel for o in rules}


def set_rules(world, *rules, channel=GENERAL):
    world.guild.get_channel(channel)._fill_overwrites({"permission_overwrites": list(rules)})


def asked_for(world):
    """The rules a new channel was made with."""
    made = [body for method, path, body, _ in world.requests if method == "POST" and path.endswith("/channels")]
    rules = made[0].get("permission_overwrites") or [] if made else []
    return {int(o["id"]): P(int(o["allow"])).view_channel and not P(int(o["deny"])).view_channel for o in rules}


async def test_a_private_channel(server):
    out = await do(server, "create_channel", name="mod-log", visible_to="staff")
    assert "only Mod, Admin can see it" in out
    assert asked_for(server) == {EVERYONE: False, BOT: True, R["Mod"]: True, R["Admin"]: True}


async def test_a_channel_for_some_people(server):
    out = await do(server, "create_channel", name="plans", visible_to="me, bob, Helper")
    assert "only olivia, bob, Helper can see it" in out
    assert asked_for(server) == {EVERYONE: False, BOT: True, OWNER: True, BOB: True, R["Helper"]: True}


async def test_without_a_word_about_it_nothing_is_set(server):
    assert (await do(server, "create_channel", name="memes")).endswith(">")
    assert asked_for(server) == {}


async def test_a_public_channel_in_a_private_category(server):
    server.add_channel(CATEGORY, "Staff area", 4, rules=[rule(EVERYONE, deny=["view_channel"])])
    await do(server, "create_channel", name="faq", category="staff area", visible_to="everyone")
    assert asked_for(server) == {EVERYONE: True}
    await do(server, "create_channel", name="faq", visible_to="everyone")
    assert asked_for(server) == {}


async def test_hide_a_channel_and_undo_it(server):
    before = [rule(R["Member"], allow=["view_channel"]), rule(EVERYONE, deny=["send_messages"])]
    set_rules(server, *before)
    out = await do(server, "edit_channel", visible_to="staff")
    assert f"made <#{GENERAL}> private, only Mod, Admin can see it" in out
    assert seen(server) == {EVERYONE: False, BOT: True, R["Mod"]: True, R["Admin"]: True}
    puts = [r[1].rsplit("/", 1)[1] for r in server.requests if "/permissions/" in r[1]]
    assert puts[0] == str(BOT) and puts[-1] == str(EVERYONE)     # it never shuts itself out
    assert not server.guild.get_channel(GENERAL).overwrites_for(server.guild.default_role).send_messages

    server.asked.clear()
    assert "public, everyone can see it" in await do(server, "undo_last")
    assert server.guild.get_channel(GENERAL).permissions_for(server.guild.default_role).view_channel
    assert not server.asked


async def test_bots_keep_their_access(server):
    helper = server.add_role(4 * 10**17 + 50, "Logger", 1)
    helper.managed, helper.tags = True, discord.RoleTags({"bot_id": "5"})
    set_rules(server, rule(helper.id, allow=["view_channel"]))
    await do(server, "edit_channel", visible_to="Helper")
    assert seen(server) == {helper.id: True, BOT: True, R["Helper"]: True, EVERYONE: False}


async def test_let_someone_in_and_out(server):
    await do(server, "edit_channel", visible_to="Helper")
    assert "only Helper, bob can see it" in await do(server, "edit_channel", visible_to="+bob")
    assert "only Helper, bob, bobby can see it" in await do(server, "edit_channel", visible_to="+bobby")
    assert "only Helper, bobby can see it" in await do(server, "edit_channel", visible_to="-bob")
    assert seen(server)[BOBBY] and BOB not in seen(server)
    assert "how it is already: only Helper, bobby" in await do(server, "edit_channel", visible_to="-bob")
    await do(server, "undo_last")
    assert seen(server)[BOBBY] and seen(server)[BOB] and seen(server)[R["Helper"]]


async def test_showing_it_to_everyone_is_asked_first(server):
    await do(server, "edit_channel", visible_to="staff")
    server.answer = False
    assert "you said no" in await server.says(OWNER, "yahoo show it", [("edit_channel", {"visible_to": "everyone"})])
    question = said_in(server.did("POST", f"/channels/{GENERAL}/messages")[0][2])
    assert seen(server)[EVERYONE] is False and f"let everyone see <#{GENERAL}>" in question
    server.answer = True
    assert "public, everyone can see it" in await do(server, "edit_channel", visible_to="everyone")
    assert "how it is already" in await do(server, "edit_channel", visible_to="everyone")
    assert "everyone can see that channel already" in await do(server, "edit_channel", visible_to="+bob")
    assert "only Mod, Admin can see it" in await do(server, "undo_last")


async def test_it_takes_the_permission_to_change_permissions(server):
    server.guild.get_role(R["Mod"])._permissions = P(manage_channels=True).value
    assert "'manage roles' permission" in await do(server, "edit_channel", by=MOD, visible_to="staff")
    assert not server.did("PUT", "/permissions/")


async def test_the_one_who_asks_can_see_it_too(server):
    assert "only bob, mia can see it" in await do(server, "create_channel", by=MOD, name="x", visible_to="bob")
    assert "only Mod, Admin can see it" in await do(server, "create_channel", by=MOD, name="y", visible_to="staff")
    assert "only admins can see it" in await do(server, "create_channel", name="z", visible_to="admins")


async def test_a_role_and_a_member_with_the_same_name(server):
    server.add_role(4 * 10**17 + 50, "bobcats", 1)
    assert "only bob can see it" in await do(server, "create_channel", name="x", visible_to="bob")
    server.add_role(4 * 10**17 + 51, "Bob", 1)
    out = await do(server, "create_channel", name="y", visible_to="bob")
    assert "several roles or members match" in out and "bob (a member, id" in out and "Bob (a role, id" in out and not asked_for(server)
    assert "no role or member matches 'zoe'" in await do(server, "create_channel", name="y", visible_to="zoe")


async def test_threads_follow_their_channel(server):
    server.add_thread(SECOND, "plans")
    assert "that's a thread" in await do(server, "edit_channel", channel="plans", visible_to="staff")


async def test_private_isnt_forgotten(server):
    """The AI once made a public channel and called it done."""
    order = "yahoo make a private channel called mod-log"
    out = await server.says(OWNER, order, [("create_channel", {"name": "mod-log", "visible_to": "staff", "reply": "done"})])
    assert "only Mod, Admin can see it" in out      # and that took one request
    await server.says(OWNER, order + "s", [("create_channel", {"name": "mod-logs", "reply": "done"})], "oh, it's public")
    assert "If they asked for something you haven't done" in server.results[0]


async def test_no_second_channel_by_mistake(server):
    """Told to make #big-news private, one AI made another #big-news."""
    out = await do(server, "create_channel", name="Big News", visible_to="staff")
    assert "already is a channel called Big News. Use edit_channel" in out and not asked_for(server)
    assert "created" in await do(server, "create_channel", name="big news", kind="voice")
    server.add_channel(CATEGORY, "Games", 4)
    assert "created" in await do(server, "create_channel", name="big news", category="games")


async def test_nobody_can_say_it_was_done_when_it_wasnt(server):
    """An AI said "it's open to everyone now" although nobody had confirmed it."""
    set_rules(server, rule(EVERYONE, deny=["view_channel"]))
    assert "I can't see general" in await do(server, "edit_channel", visible_to="everyone")
    set_rules(server, rule(EVERYONE, deny=["view_channel"]), rule(BOT, allow=["view_channel"], kind=1))
    order = [("edit_channel", {"visible_to": "everyone", "reply": "done"})]
    order.append(("lock_channel", {}))
    server.answer = None
    out = await server.says(OWNER, "yahoo lock this channel and make it public", order, "it's open to everyone now")
    assert out.startswith("it's open to everyone now\n") and out.endswith("\n-# ✗ not done: nobody confirmed in time")


async def test_a_day_of_waiting_is_said_in_hours(server):
    server.fail["POST /guilds"] = discord.RateLimited(86399.97)
    assert "It works again in 24 hours" in await do(server, "create_channel", name="x")


async def test_the_setup_card_says_how_to_hide_the_log_channel(server):
    server.store.set(GUILD, "log_channel", NEWS)
    await server.says(OWNER, "yahoo setup")
    assert "`yahoo make big-news private`" in server.text_of(server.cards()[-1])
    await do(server, "edit_channel", channel="big-news", visible_to="staff")
    await server.says(OWNER, "yahoo setup")
    assert "Nothing's in my way" in server.text_of(server.cards()[-1])
