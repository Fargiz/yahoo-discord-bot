import sqlite3

import pytest

from conftest import BOB, BOBBY, BOT, GENERAL, GUILD, NEWS, OUTSIDER, OWNER, R
from test_bot_and_ai import CALL, USER, Runner, api, openai, run  # noqa: F401
from test_extras import do
from yahoo.ai import Brain
from yahoo.config import Provider
from yahoo.storage import Storage

UNDO = [("undo_last", {})]


def expire(world):
    with world.store.db:
        world.store.db.execute("UPDATE timers SET due = 0")


def timers(world):
    return world.store.db.execute("SELECT COUNT(*) FROM timers").fetchone()[0]


@pytest.mark.parametrize("tool,args,method,path,body", [
    ("ban_member", {"member": "bob"}, "DELETE", f"/bans/{OUTSIDER}", None),
    ("give_role", {"member": "bobby", "role": "Helper"}, "DELETE", f"/members/{BOBBY}/roles/{R['Helper']}", None),
    ("take_role", {"member": "bob", "role": "Member"}, "PUT", f"/members/{BOB}/roles/{R['Member']}", None),
    ("set_nickname", {"member": "bob", "nickname": "clown"}, "PATCH", f"/members/{BOB}", {"nick": ""}),
    ("lock_channel", {}, "DELETE", "/permissions/", None),
    ("set_slowmode", {"seconds": 30}, "PATCH", f"/channels/{GENERAL}", {"rate_limit_per_user": 0}),
    ("edit_channel", {"name": "chill", "topic": "x"}, "PATCH", f"/channels/{GENERAL}", {"name": "general", "topic": ""}),
    ("edit_role", {"role": "Helper", "name": "Aide", "color": "#ff8800"}, "PATCH", f"/roles/{R['Helper']}",
     {"name": "Helper", "colors": {"primary_color": 0}}),
])
async def test_undo(world, monkeypatch, tool, args, method, path, body):
    async def member_roles(m, *roles, add):     # the fake server doesn't send updates back
        ids = [int(i) for i in m._roles]
        m._roles = type(m._roles)([*ids, *(r.id for r in roles)] if add else
                                  [i for i in ids if i not in {r.id for r in roles}])
    if tool == "ban_member":
        await world.says(OWNER, f"yahoo ban {OUTSIDER}", [(tool, {"member": str(OUTSIDER)})], "ok")
    else:
        await world.says(OWNER, "yahoo do it", [(tool, args)], "ok")
    assert not world.results[0].startswith("ERROR"), world.results[0]
    if tool == "give_role":
        await member_roles(world.guild.get_member(BOBBY), world.guild.get_role(R["Helper"]), add=True)
    if tool == "take_role":
        await member_roles(world.guild.get_member(BOB), world.guild.get_role(R["Member"]), add=False)
    out = await world.says(OWNER, "yahoo undo that", UNDO, "ok")
    assert "ERROR" not in world.results[0] and "✓" in out, world.results[0]
    hits = world.did(method, path)
    assert hits
    if body:
        assert body.items() <= hits[-1][2].items()
    await world.says(OWNER, "yahoo undo that", UNDO, "ok")
    assert "nothing to undo" in world.results[0]


async def test_undo_move_role(world):
    await world.says(OWNER, "yahoo Member up", [("move_role", {"role": "Member", "direction": "up"})], "ok")
    world.guild.get_role(R["Member"]).position, world.guild.get_role(R["Helper"]).position = 2, 1
    await world.says(OWNER, "yahoo undo", UNDO, "ok")
    body = world.did("PATCH", "/roles")[0][2]
    assert {(int(x["id"]), x["position"]) for x in body} == {(R["Member"], 1), (R["Helper"], 2)}


@pytest.mark.parametrize("before,tool,args", [
    ({"automod": {"spam": True}}, "set_automod", {"rule": "all", "on": True}),
    ({}, "set_automod", {"rule": "all", "on": True}),
    ({}, "ignore_channel", {"ignored": True}),
    ({}, "set_warning_step", {"warnings": 2, "mute_minutes": 120}),
    ({"warning_steps": {3: 60}, "automod": {"warnings": True}}, "set_warning_step", {"warnings": 2, "mute_minutes": 120}),
    ({"warning_steps": {2: 30, 3: 60}}, "set_warning_step", {"warnings": 2, "mute_minutes": 0}),
    ({}, "trust_role", {"role": "Mod", "trusted": True}),
    ({"trusted_roles": [R["Mod"]]}, "trust_role", {"role": "Mod", "trusted": False}),
    ({}, "set_rank_ladder", {"roles": "Member, Helper"}),
    ({"rank_ladder": [R["Member"], R["Mod"]]}, "set_rank_ladder", {"roles": "none"}),
    ({}, "set_log_channel", {"channel": "big-news"}),
    ({"log_channel": NEWS}, "set_log_channel", {"channel": "general"}),
    ({"log_channel": NEWS}, "set_log_channel", {"on": False}),
    ({}, "set_always_on", {"on": True}),
])
async def test_undo_settings(world, before, tool, args):
    """"undo that" after a change of settings used to say it can't be done."""
    for key, value in before.items():
        world.store.set(GUILD, key, value)
    old = await do(world, "show_settings")
    out = await world.says(OWNER, "yahoo do it", [(tool, args)], "ok")
    assert "✓" in out and await do(world, "show_settings") != old, out
    out = await world.says(OWNER, "yahoo undo that", UNDO, "ok")
    assert "✓" in out and "ERROR" not in world.results[0], world.results[0]
    assert await do(world, "show_settings") == old


async def test_nothing_changed_so_nothing_to_undo(world):
    world.store.set(GUILD, "always_on", [GENERAL])
    await world.says(OWNER, "yahoo reply to everything", [("set_always_on", {"on": True})], "ok")
    await world.says(OWNER, "yahoo undo", UNDO, "ok")
    assert "can't be undone" in world.results[0] and world.store.get(GUILD, "always_on") == [GENERAL]


async def test_cleared_warnings_come_back(world, tmp_path):
    for reason in ("spam", "more; spam"):
        world.store.warn(GUILD, BOB, OWNER, reason)
    old = world.store.warnings(GUILD, BOB)
    clear = [("clear_warnings", {"member": "bob"})]
    assert "✓ cleared 2 warnings of bob" in await world.says(OWNER, "yahoo clear bob's warnings", clear, "ok")
    assert "has no warnings" in await do(world, "clear_warnings", member="bob")
    assert "✓ gave bob back 2 warnings" in await world.says(OWNER, "yahoo undo", UNDO, "ok")
    same = [{k: v for k, v in w.items() if k != "id"} for w in world.store.warnings(GUILD, BOB)]
    assert same == [{k: v for k, v in w.items() if k != "id"} for w in old]
    assert "no tool called" in await do(world, "give_back_warnings", member="bob", saved="[]")
    await world.says(OWNER, "yahoo clear bob's warnings", clear, "ok")
    with world.store.db:
        world.store.db.execute("UPDATE actions SET at = at - 90000")
    assert world.store.backup(tmp_path, 7)
    await world.says(OWNER, "yahoo undo", UNDO, "ok")
    assert "can't be undone" in world.results[0] and not world.store.warnings(GUILD, BOB)


async def test_undo_never_skips_to_an_older_action(world):
    await world.says(OWNER, "yahoo lock", [("lock_channel", {})], "ok")
    await world.says(OWNER, "yahoo kick bob", [("kick_member", {"member": "bob"})], "ok")
    out = await world.says(OWNER, "yahoo undo", UNDO, "can't")
    assert "can't be undone: kicked bob" in world.results[0] and "✓" not in out
    assert not world.did("PUT", "/permissions/")


async def test_undo_only_touches_your_own_commands(world):
    await world.says(OWNER, "yahoo lock", [("lock_channel", {})], "ok")
    assert world.store.last_batch(GUILD, OWNER) and not world.store.last_batch(GUILD, BOB)


async def test_timed_lock_ends_once(world):
    out = await world.says(OWNER, "yahoo lock for 30 min", [("lock_channel", {"minutes": 30})], "ok")
    assert "for 30 min" in out
    world.requests.clear()
    await world.bot.run_timers()
    assert not world.requests               # not due yet
    expire(world)
    await world.bot.run_timers()
    ch = world.guild.get_channel(GENERAL)
    assert ch.overwrites_for(world.guild.default_role).send_messages is None
    assert timers(world) == 0
    assert world.store.recent_actions(GUILD, 1)[0]["by_id"] == BOT


async def test_manual_change_cancels_the_timer(world):
    await world.says(OWNER, "yahoo lock for 30 min", [("lock_channel", {"minutes": 30})], "ok")
    await world.says(OWNER, "yahoo unlock", [("unlock_channel", {})], "ok")
    assert timers(world) == 0
    await world.says(OWNER, "yahoo lock", [("lock_channel", {})], "ok")
    await world.bot.run_timers()
    assert world.guild.get_channel(GENERAL).overwrites_for(world.guild.default_role).send_messages is False


async def test_timed_ban_and_role(world):
    await world.says(OWNER, f"yahoo ban {OUTSIDER} for a day",
                     [("ban_member", {"member": str(OUTSIDER), "minutes": 1440})], "ok")
    assert "for 1 day" in world.results[0]
    await world.says(OWNER, "yahoo helper for an hour",
                     [("give_role", {"member": "bobby", "role": "Helper", "minutes": 60})], "ok")
    m = world.guild.get_member(BOBBY)
    m._roles = type(m._roles)([R["Helper"]])
    expire(world)
    world.requests.clear()
    await world.bot.run_timers()
    assert world.did("DELETE", f"/bans/{OUTSIDER}")
    assert world.did("DELETE", f"/members/{BOBBY}/roles/{R['Helper']}")


async def test_bad_time_limit_changes_nothing(world):
    for call in [("lock_channel", {"minutes": -5}), ("give_role", {"member": "bobby", "role": "Helper", "minutes": 0}),
                 ("ban_member", {"member": "bob", "minutes": 10**9}), ("set_slowmode", {"seconds": 5, "minutes": 0})]:
        await world.says(OWNER, "yahoo do it", [call], "ok")
        assert "time limit" in world.results[0]
        assert [r for r in world.requests if r[0] != "GET" and not r[1].endswith("/messages")] == []


async def test_rate_limit_mid_command_is_waited_out(api):  # noqa: F811
    api.queue = [(200, openai(calls=[CALL])), (500, {}), (200, openai("done"))]
    r = Runner(touch=True)
    import yahoo.ai as ai
    real, ai.cooldown_for = ai.cooldown_for, lambda *a: 0.01
    try:
        assert await run(Brain([Provider("A", "k", "m", api.url)]), r) == "done"
    finally:
        ai.cooldown_for = real
    assert len(r.calls) == 1


def test_old_database_is_upgraded(tmp_path):
    db = sqlite3.connect(tmp_path / "old.db")
    db.execute("CREATE TABLE actions (id INTEGER PRIMARY KEY, guild_id INTEGER, by_id INTEGER, tool TEXT, "
               "summary TEXT, at INTEGER)")
    db.execute("INSERT INTO actions VALUES (1, 2, 3, 'x', 'did x', 5)")
    db.commit(), db.close()
    store = Storage(tmp_path / "old.db")
    store.log_action(2, 3, "y", "did y", 9, ("z", {}))
    assert [a["summary"] for a in store.last_batch(2, 3)] == ["did y"]
    store.close()
