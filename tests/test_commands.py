import asyncio
import datetime

import discord
import pytest

from conftest import (BOB, BOBBY, BOT, GENERAL, GUILD, MOD, NEWS, OUTSIDER, OWNER, R,
                      message, now_id, parts_of, said_in)
from test_extras import do
from yahoo import config
from yahoo.actions import reordered
from yahoo.toolkit import TOOLS, ConfirmView, is_vague, words_of, yes_or_no


async def test_mute_him_from_reply(world):
    rude = message(now_id(50), BOB, "you all suck")
    out = await world.says(OWNER, "yahoo mute him for an hour",
                           [("mute_member", {"member": "bob", "minutes": 60})], "done", reply_to=rude)
    assert "✓ muted bob for 1 hour" in out
    (_, path, body, reason), = world.did("PATCH", f"/members/{BOB}")
    assert body["communication_disabled_until"] and "olivia" in reason
    assert "[replied] bob: you all suck" in world.brain.seen[0]["messages"][-1]["content"]


async def test_two_orders_in_one_message(world):
    bad = message(now_id(50), BOB, "spam")
    out = await world.says(OWNER, "yahoo delete that and mute him", [
        ("delete_message", {"message": "replied"}), ("mute_member", {"member": "bob"})], "ok", reply_to=bad)
    assert "deleted a message from bob" in out and "muted bob" in out
    assert world.did("DELETE", f"/messages/{bad['id']}")


async def test_members_get_chat_without_tools(world):
    out = await world.says(BOB, "yahoo ban mia", "nah")
    assert out == "nah" and world.brain.seen[0]["tools"] == []


async def test_trusted_role_gets_tools_but_not_owner_tools(world):
    await world.says(MOD, "yahoo hi", "hey")
    assert world.brain.seen[-1]["tools"] == []
    await world.says(OWNER, "yahoo listen to mods", [("trust_role", {"role": "Mod", "trusted": True})], "ok")
    assert world.asked == [OWNER]
    await world.says(MOD, "yahoo mute bob", [("mute_member", {"member": "bob"}),
                                             ("trust_role", {"role": "Member", "trusted": True}),
                                             ("kick_member", {"member": "bob"})], "ok")
    assert "trust_role" not in world.brain.seen[-1]["tools"]
    assert world.results[0].startswith("muted")
    assert "aren't allowed" in world.results[1]
    assert "person asking doesn't have the 'kick members'" in world.results[2]
    assert not world.did("DELETE", "/members/")


@pytest.mark.parametrize("who,why", [("ada", "server owner"), ("Yahoo", "myself"), ("me", "person asking")])
async def test_protected_people(world, who, why):
    await world.says(OWNER, "yahoo mute", [("mute_member", {"member": who})], "no")
    assert why in world.results[0] and not world.did("PATCH", "/members/")


async def test_mod_cannot_touch_higher_rank(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    await world.says(MOD, "yahoo mute olivia", [("mute_member", {"member": "olivia"})], "no")
    assert "isn't below the asker's" in world.results[0]


async def test_ambiguous_name_asks(world):
    await world.says(OWNER, "yahoo mute bo", [("mute_member", {"member": "bo"})], "which one?")
    assert "several members match" in world.results[0] and not world.did("PATCH", "/members/")


async def test_ban_needs_confirmation(world):
    for answer, why in ((False, "you said no"), (None, "nobody confirmed in time")):
        world.answer = answer
        out = await world.says(OWNER, "yahoo ban bob", [("ban_member", {"member": "bob"})])
        assert not world.did("PUT", "/bans/") and "✓" not in out and f"✗ not done: {why}" in out
    world.answer = True
    out = await world.says(OWNER, "yahoo ban bob", [("ban_member", {"member": "bob"})], "gone")
    assert world.did("PUT", f"/bans/{BOB}") and "✓ banned bob" in out


async def test_only_the_asker_can_press_the_button():
    class Response:
        async def send_message(self, *a, **k): ...
    view = ConfirmView(OWNER, "ban bob?")
    make = lambda uid: type("I", (), {"user": type("U", (), {"id": uid}), "response": Response()})()  # noqa: E731
    assert await view.interaction_check(make(OWNER)) is True
    assert await view.interaction_check(make(BOB)) is False


# Typing the answer instead of pressing the button

async def ban_bob(world, *then):
    """Olivia wants bob banned, and these messages follow while Yahoo waits for her answer."""
    world.answer = None
    job = asyncio.create_task(world.says(OWNER, "yahoo ban bob", [("ban_member", {"member": "bob"})], "gone"))
    while not world.bot.questions:
        await asyncio.sleep(0)
    for who, said, *reply_to in then:
        await world.hears(who, said, *reply_to)
    out = await job
    assert not world.bot.questions
    closed = world.did("PATCH", f"/channels/{GENERAL}/messages/")[0][2]
    assert "ban **bob**" in said_in(closed) and not [p for p in parts_of(closed["components"]) if p["type"] == 2]
    assert bool(world.did("PUT", "/bans/")) == ("✓ banned bob" in out)
    return out


@pytest.mark.parametrize("then", [
    [(OWNER, "yes")],
    [(OWNER, "Yahoo, yes do it!")],
    [(BOB, "what did i do"), (OWNER, "yahoo yes")],
    [(BOB, "what did i do"), (OWNER, "yep", message(now_id(1), BOT, "ban bob?"))],
])
async def test_typed_yes(world, monkeypatch, then):
    monkeypatch.setattr(config, "CONFIRM_SECONDS", 5)
    assert "✓ banned bob" in await ban_bob(world, *then)


async def test_typed_no(world, monkeypatch):
    monkeypatch.setattr(config, "CONFIRM_SECONDS", 5)
    assert "you said no" in await ban_bob(world, (OWNER, "nah"))
    assert "you said no" in await ban_bob(world, (BOB, "don't!"), (OWNER, "yahoo don't"))


@pytest.mark.parametrize("then", [
    [(BOB, "yahoo yes")],
    [(MOD, "should he go?"), (OWNER, "yes")],
    [(OWNER, "he was warned"), (OWNER, "yes")],
    [(OWNER, "yes", message(now_id(1), MOD, "lunch?"))],
    [(OWNER, "yes but only for a day")],
])
async def test_a_yes_to_someone_else_bans_nobody(world, monkeypatch, then):
    monkeypatch.setattr(config, "CONFIRM_SECONDS", 0.2)
    assert "nobody confirmed" in await ban_bob(world, *then)


@pytest.mark.parametrize("meaning, ways", [
    (True, ["yes", "YES!!", "yahoo yes", "yep, do it", "ok", "sure, go ahead", "yes please", "please do it", "I'm sure"]),
    (False, ["no", "Nah.", "don't", "don’t do it", "yahoo cancel that", "no thanks", "nevermind", "yahoo stop"]),
    (None, ["", "yahoo", "please", "thanks", "no do it", "yes no", "yes but for a day", "not sure", "yesterday", "nobody"]),
])
def test_what_counts_as_yes_or_no(meaning, ways):
    assert [yes_or_no(said) for said in ways] == [meaning] * len(ways)


async def test_outside_id_only_if_typed_by_the_person(world):
    await world.says(OWNER, "yahoo ban that guy", [("ban_member", {"member": str(OUTSIDER)})], "no")
    assert not world.did("PUT", "/bans/")


async def test_unban(world):
    out = await world.says(OWNER, "yahoo unban gone", [("unban_user", {"user": "gone"})], "ok")
    assert "unbanned gone" in out and world.did("DELETE", f"/bans/{OUTSIDER}")


async def test_purge_filters_and_keeps_pins(world):
    world.past = [message(now_id(100 - i, i), BOB if i % 2 else BOBBY, f"m{i}", pinned=i == 9) for i in range(10)]
    out = await world.says(OWNER, "yahoo delete bob's last 3",
                           [("delete_messages", {"count": 3, "from_member": "bob"})], "ok")
    ids = world.did("POST", "bulk-delete")[0][2]["messages"]
    assert [str(i) for i in ids] == [world.past[i]["id"] for i in (7, 5, 3)]
    assert "deleted 3 messages" in out and not world.asked


async def test_big_purge_confirms_and_old_messages_skipped(world):
    world.past = [message(now_id(500 - i, i), BOB, "x") for i in range(30)] + [message(now_id(20 * 86400), BOB, "old")]
    await world.says(OWNER, "yahoo nuke 50", [("delete_messages", {"count": "50"})], "ok")
    assert world.asked and len(world.did("POST", "bulk-delete")[0][2]["messages"]) == 30


async def test_message_from_other_channel_refused(world):
    bad = message(now_id(50), BOB, "spam")
    await world.says(OWNER, "yahoo delete that", [("delete_message", {"message": "replied", "channel": "big news"})],
                     "no", reply_to=bad)
    assert "another channel" in world.results[0]


def test_reorder():
    order = ["a", "b", "c", "d"]
    assert reordered(order, "b", "up") == ["a", "c", "b", "d"]
    assert reordered(order, "c", "down", 9) == ["c", "a", "b", "d"]
    assert reordered(order, "a", "above", other="c") == ["b", "c", "a", "d"]
    assert reordered(order, "d", "below", other="b") == ["a", "d", "b", "c"]


async def test_move_role(world):
    out = await world.says(OWNER, "yahoo move Member up", [("move_role", {"role": "member", "direction": "up"})], "ok")
    body = world.did("PATCH", "/roles")[0][2]
    assert {(int(x["id"]), x["position"]) for x in body} == {(R["Member"], 2), (R["Helper"], 1)}
    assert "above Helper" in out
    await world.says(OWNER, "yahoo Admin down", [("move_role", {"role": "Admin", "direction": "down"})], "no")
    assert "isn't below mine" in world.results[0]


async def test_promote(world):
    await world.says(OWNER, "yahoo promote bob", [("promote_member", {"member": "bob", "direction": "up"})], "no")
    assert "no rank ladder" in world.results[0]
    await world.says(OWNER, "yahoo ranks", [("set_rank_ladder", {"roles": "Member, Helper, Mod"})], "ok")
    out = await world.says(OWNER, "yahoo promote bob", [("promote_member", {"member": "bob", "direction": "up"})], "ok")
    assert "promoted bob to Helper" in out
    assert world.did("PUT", f"/members/{BOB}/roles/{R['Helper']}") and world.did("DELETE", f"/roles/{R['Member']}")
    assert not world.asked


async def test_powerful_role_confirms(world):
    world.answer = False
    await world.says(OWNER, "yahoo give bob mod", [("give_role", {"member": "bob", "role": "Mod"})], "ok")
    assert world.asked and not world.did("PUT", "/roles/")


async def test_lock_and_unlock_restores(world):
    out = await world.says(OWNER, "yahoo lock", [("lock_channel", {})], "ok")
    calls = world.did("PUT", "/permissions/")
    assert "locked" in out and len(calls) == 1 and calls[0][1].endswith(str(GUILD))     # admins can type anyway
    assert discord.Permissions(int(calls[0][2]["deny"])).send_messages
    everyone, ch = world.guild.default_role, world.guild.get_channel(GENERAL)
    await world.says(OWNER, "yahoo lock", [("lock_channel", {})], "ok")
    assert "already locked" in world.results[0]
    await world.says(OWNER, "yahoo unlock", [("unlock_channel", {})], "ok")
    assert "unlocked" in world.results[0] and ch.overwrites_for(everyone).send_messages is None


async def test_ping_is_opt_in(world):
    await world.says(OWNER, "yahoo say hi", [("send_message", {"message": "@everyone hi", "channel": "#big news"})], "ok")
    body = world.did("POST", f"/channels/{NEWS}/messages")[0][2]
    assert "everyone" not in body["allowed_mentions"]["parse"] and not world.asked
    await world.says(OWNER, "yahoo ping", [("send_message", {"message": "hi", "ping": "everyone"})], "ok")
    assert world.asked and any(b["allowed_mentions"]["parse"] == ["everyone"] for _, _, b, _ in
                               world.did("POST", f"/channels/{GENERAL}/messages") if b.get("allowed_mentions"))


@pytest.mark.parametrize("tool,args,method,path", [
    ("unmute_member", {"member": "bob"}, None, "isn't muted"),
    ("kick_member", {"member": "bob"}, "DELETE", f"/members/{BOB}"),
    ("warn_member", {"member": "bob", "reason": "spam"}, "POST", "/users/@me/channels"),
    ("set_nickname", {"member": "bob", "nickname": "clown"}, "PATCH", f"/members/{BOB}"),
    ("dm_member", {"member": "bob", "message": "yo"}, "POST", "/users/@me/channels"),
    ("move_in_voice", {"member": "bob"}, None, "isn't in voice"),
    ("set_slowmode", {"seconds": 10}, "PATCH", f"/channels/{GENERAL}"),
    ("edit_channel", {"name": "chill", "topic": "vibes"}, "PATCH", f"/channels/{GENERAL}"),
    ("create_channel", {"name": "memes"}, "POST", "/channels"),
    ("create_channel", {"name": "vc", "kind": "voice"}, "POST", "/channels"),
    ("delete_channel", {"name": "big-news"}, "DELETE", f"/channels/{NEWS}"),
    ("give_role", {"member": "bobby", "role": "Helper"}, "PUT", f"/roles/{R['Helper']}"),
    ("take_role", {"member": "bob", "role": "Member"}, "DELETE", f"/roles/{R['Member']}"),
    ("create_role", {"name": "VIP", "color": "gold"}, "POST", "/roles"),
    ("edit_role", {"role": "Helper", "color": "#ff8800"}, "PATCH", f"/roles/{R['Helper']}"),
    ("delete_role", {"role": "Helper"}, "DELETE", f"/roles/{R['Helper']}"),
])
async def test_every_other_action(world, tool, args, method, path):
    await world.says(OWNER, "yahoo do it", [(tool, args)], "ok")
    if method:
        assert not world.results[0].startswith("ERROR"), world.results[0]
        assert world.did(method, path)
    else:
        assert path in world.results[0]


@pytest.mark.parametrize("tool,args", [
    ("find_members", {"name": "bo"}), ("find_members", {"role": "Mod"}), ("server_info", {}),
    ("member_info", {"member": "bob"}), ("recent_actions", {}), ("show_settings", {}),
    ("set_log_channel", {"channel": "big-news"}),
    ("set_always_on", {"on": True}), ("forget_chat", {}),
])
async def test_info_and_settings(world, tool, args):
    await world.says(OWNER, "yahoo", [(tool, args)], "ok")
    assert not world.results[0].startswith("ERROR"), world.results[0]


async def test_who_joined_today(world):
    """Yahoo couldn't look this up, so an AI made up "nobody new has joined"."""
    now = discord.utils.utcnow()
    for m in world.guild.members:
        m.joined_at = now - datetime.timedelta(days=400)
    world.guild.get_member(BOBBY).joined_at = now - datetime.timedelta(days=2)
    world.guild.get_member(BOB).joined_at = now
    assert (await do(world, "find_members", joined_days=1)).startswith("1 found\nbob (username bob), joined 2")
    both = await do(world, "find_members", joined_days=3)
    assert both.startswith("2 found") and both.index("username bob)") < both.index("username bobby")
    for everyone in (0, 10**9):
        assert (await do(world, "find_members", joined_days=everyone)).startswith(f"{len(world.guild.members)} found")
    world.guild.me._user.bot = True
    assert "username Yahoo, a bot)" in await do(world, "find_members", name="yahoo")


async def test_facts_about_the_server(world):
    world.guild.me._user.bot = True
    out = await do(world, "server_info")
    assert f"Members: {world.guild.member_count}, 1 of them bots" in out and "Made: 20" in out, out


async def test_pin(world):
    m = message(now_id(50), BOB, "gold")
    out = await world.says(OWNER, "yahoo pin", [("pin_message", {"message": "replied"})], "ok", reply_to=m)
    assert "pinned a message" in out and world.did("PUT", "pins")


async def test_actions_are_logged_to_channel(world):
    world.store.set(GUILD, "log_channel", NEWS)
    await world.says(OWNER, "yahoo mute bob", [("mute_member", {"member": "bob"})], "ok")
    assert "muted bob" in world.did("POST", f"/channels/{NEWS}/messages")[0][2]["content"]
    assert world.store.recent_actions(GUILD, 5)[0]["summary"] == "muted bob for 10 min"


async def test_the_log_names_channels_that_are_gone(world):
    """Links to a deleted channel all turn into "#unknown"."""
    world.store.set(GUILD, "log_channel", NEWS)
    out = await world.says(OWNER, "yahoo call this plans and lock it",
                           [("edit_channel", {"name": "plans"}), ("lock_channel", {})], "ok")
    assert f"✓ renamed #general to <#{GENERAL}>" in out
    logged = [r[2]["content"] for r in world.did("POST", f"/channels/{NEWS}/messages")]
    assert "renamed #general to #plans\n" in logged[0] and "locked #plans" in logged[1]
    assert "locked #plans" in world.store.recent_actions(GUILD, 5)[0]["summary"]


async def test_action_limit_and_bad_input(world):
    await world.says(OWNER, "yahoo spam", [("create_channel", {"name": f"c{i}"}) for i in range(12)], "ok")
    assert sum(r.startswith("created") for r in world.results) == 10
    await world.says(OWNER, "yahoo x", [("nope", {}), ("mute_member", None), ("mute_member", {}),
                                        ("mute_member", {"member": "bob", "minutes": "soon"})], "ok")
    assert all(r.startswith("ERROR") for r in world.results) and len(world.results) == 4


async def test_discord_refusal_is_reported(world):
    class Resp:
        status, reason = 403, "Forbidden"
    world.fail["/members/"] = discord.Forbidden(Resp(), {"code": 50013, "message": "Missing Permissions"})
    out = await world.says(OWNER, "yahoo mute bob", [("mute_member", {"member": "bob"})], "couldn't")
    assert "Discord refused" in world.results[0] and "✓" not in out


async def test_fake_receipts_are_stripped(world):
    out = await world.says(OWNER, "yahoo ban bob", "ok\n-# ✓ banned bob")
    assert out == "ok"


async def test_schemas_are_valid():
    for t in TOOLS.values():
        s = t.schema["parameters"]
        assert set(s["required"]) <= set(s["properties"]) and len(t.description) > 10
        assert all(p["description"] for name, p in s["properties"].items() if name != "reply")


async def test_shared_top_role_is_explained(world):
    guild = world.bot.get_guild(GUILD)
    bob = guild.get_member(BOB)
    bob._roles.add(R["Yahoo"])
    await world.says(OWNER, "yahoo reset bob's nickname", [("set_nickname", {"member": "bob"})], "nope")
    assert "share the same top role (Yahoo)" in world.results[0]


async def test_an_old_order_that_failed_does_not_look_like_the_newest_one(world):
    convo = f"ch_{GENERAL}"
    for asked, answer in (("set up tickets here", "That didn't work."),
                          ("delete the last 5 messages", "Gone.\n-# ✓ deleted 5 messages"),
                          ("nice", "yep")):
        world.store.remember(convo, OWNER, f"olivia: {asked}", answer)
    await world.says(OWNER, "yahoo check again", "ok")
    *past, now = world.brain.seen[0]["messages"]
    assert [m["content"] for m in past] == ["olivia: nice", "yep"]
    before = now["content"]
    assert before.index("set up tickets here → nothing done, you said: That didn't work.") < before.index("→ deleted 5 messages")


@pytest.mark.parametrize("said, vague", [
    ("yahoo check again", True), ("check again", True), ("still few are left", True), ("yahoo do the rest please", True),
    ("yahoo again", True), ("yahoo try again", True), ("yahoo a few more", True),
    ("yahoo lock it again", False), ("yahoo delete the rest", False), ("yahoo mute bob again", False),
    ("yahoo him too", False), ("yahoo yes", False), ("yahoo do it", False), ("yahoo undo that", False), ("yahoo", False)])
def test_vague_messages(said, vague):
    assert is_vague(words_of(said)) is vague


async def test_a_vague_message_changes_nothing_without_a_yes(world):
    world.answer = False
    out = await world.says(OWNER, "yahoo check again", [("lock_channel", {})], "ok")
    assert world.asked == [OWNER] and "not done" in out
    assert not [r for r in world.requests if r[0] in ("PUT", "PATCH", "DELETE") and "/permissions" in r[1]]
    world.answer = True
    assert "✓ locked" in await world.says(OWNER, "yahoo check again", [("lock_channel", {})], "ok")


async def test_the_question_says_what_would_happen(world):
    await world.says(OWNER, "yahoo do the rest", [("set_slowmode", {"seconds": 45})], "ok")
    question = world.text_of(next(c for c in world.cards() if "is this what you mean" in world.text_of(c)))
    assert "is this what you mean?" in question and "**seconds** · 45" in question and "**channel** · general" in question


async def test_a_vague_message_never_deletes_without_a_yes(world):
    for n in range(3):
        old = message(now_id(60 + n), BOB, f"n{n}")
        world.stored[old["id"]] = {**old, "components": []}
    world.past = [message(now_id(60 + n), BOB, f"n{n}") for n in range(3)]
    world.answer = False
    await world.says(OWNER, "yahoo check again", [("delete_messages", {"count": 50})], "ok")
    assert world.asked == [OWNER] and not world.did("POST", "/bulk-delete")


async def test_a_clear_message_is_not_asked_about(world):
    await world.says(OWNER, "yahoo lock it again", [("lock_channel", {})], "ok")
    assert not world.asked
