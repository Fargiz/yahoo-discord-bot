import discord
import pytest

from conftest import ADMIN, BOB, BOBBY, BOT, GENERAL, GUILD, MOD, NEWS, OUTSIDER, OWNER, R, http_error, message, now_id
from yahoo import config
from yahoo.reports import reason_in

LOGS = 3 * 10**17 + 50


@pytest.fixture
def staffed(world):
    """A server with a private log channel."""
    world.add_channel(LOGS, "mod-log", rules=[{"id": str(GUILD), "type": 0, "allow": "0", "deny": "1024"},
                                             {"id": str(R["Mod"]), "type": 0, "allow": "1024", "deny": "0"}])
    world.store.set(GUILD, "log_channel", LOGS)
    return world


def bad_one(world, uid=BOBBY, said="you all suck", age=30):
    bad = message(now_id(age), uid, said)
    world.stored[bad["id"]] = {**bad, "components": []}
    return bad


async def reported(world, said="yahoo report this", bad=None, uid=BOB):
    await world.says(uid, said, reply_to=bad or bad_one(world))
    return world.cards(LOGS)[-1] if world.cards(LOGS) else None


def changed(world):
    """What was done to the server, apart from messages."""
    return [r[:2] for r in world.requests if r[0] in ("DELETE", "PATCH", "PUT")]


@pytest.mark.parametrize("said, why", [
    ("yahoo report this", ""), ("Yahoo report", ""), ("yahoo can you report him pls?", ""), ("yahoo report it to the mods!!", ""),
    ("yahoo report this, he's been spamming me", "he's been spamming me"), ("yahoo report this for spam", "spam"),
    ("he's a scammer yahoo, report that", "he's a scammer"), ("@bobby yahoo report this guy for being weird", "being weird"),
    ("yahoo i want to report this message because it's racist", "it's racist")])
def test_asking_for_a_report(said, why):
    assert reason_in(said) == why


@pytest.mark.parametrize("said", [
    "yahoo did you report him?", "yahoo don't report this", "yahoo should i report him?", "yahoo thanks for the report",
    "yahoo how do i report this", "yahoo what does this report say", "yahoo hi"])
def test_not_asking_for_a_report(said):
    assert reason_in(said) is None


async def test_the_staff_gets_it_and_the_channel_sees_nothing(staffed):
    card = await reported(staffed, "yahoo report this, he keeps insulting people")
    said = staffed.text_of(card)
    assert not staffed.brain.seen
    assert "> you all suck" in said and f"<@{BOBBY}> (bobby) in <#{GENERAL}>" in said
    assert f"Reported by <@{BOB}> (bob): he keeps insulting people" in said
    assert staffed.buttons_of(card) == ["Delete it", "Mute for 1 hour", "Ignore"]
    assert [m for m, _ in changed(staffed)] == ["DELETE"]       # the request itself, so nobody sees who reported
    thanks = [b for m, p, b, _ in staffed.requests if m == "POST" and p == f"/channels/{GENERAL}/messages"]
    assert len(thanks) == 1 and "bob" not in str(thanks[0]) and "message_reference" not in thanks[0]
    sent = next(b for m, p, b, _ in staffed.requests if p == f"/channels/{LOGS}/messages")
    assert sent["allowed_mentions"] == {"parse": [], "replied_user": False} or not sent["allowed_mentions"].get("parse")


async def test_delete_then_mute(staffed):
    card = await reported(staffed)
    bad_id = next(i for i, m in staffed.stored.items() if m["content"] == "you all suck")
    assert not await staffed.press(OWNER, card, "report:delete")
    assert staffed.did("DELETE", f"/channels/{GENERAL}/messages/{bad_id}")
    assert "✓ **olivia** deleted a message from bobby" in staffed.text_of(card)
    assert staffed.buttons_of(card) == ["Mute for 1 hour"]
    assert not await staffed.press(OWNER, card, "report:mute")
    assert staffed.did("PATCH", f"/members/{BOBBY}")
    assert "deleted a message from bobby\n✓ **olivia** muted bobby for 1 hour" in staffed.text_of(card)
    assert staffed.buttons_of(card) == [] and "you all suck" in staffed.text_of(card)
    assert [a["tool"] for a in staffed.store.recent_actions(GUILD, 5)] == ["mute_member", "delete_message"]
    assert not staffed.asked        # a button press is a decision already


async def test_ignore(staffed):
    card = await reported(staffed)
    await staffed.press(MOD, card, "report:ignore")
    assert "✓ **mia** ignored it" in staffed.text_of(card) and staffed.buttons_of(card) == []
    assert not changed(staffed)


async def test_discord_permissions_decide_who_may_press(staffed):
    """Mia isn't trusted with commands here, but she could delete and mute by hand as well."""
    card = await reported(staffed)
    assert not await staffed.press(MOD, card, "report:mute")
    assert staffed.did("PATCH", f"/members/{BOBBY}")
    for button in ("report:delete", "report:ignore"):
        card = await reported(staffed, bad=bad_one(staffed, said=f"again {button}"))
        said = await staffed.press(BOB, card, button)
        assert said in ("you don't have the 'manage messages' permission", "that's up to the staff")
        assert not changed(staffed) and len(staffed.buttons_of(card)) == 3


async def test_nobody_mutes_someone_above_them(staffed):
    card = await reported(staffed, bad=bad_one(staffed, ADMIN))
    assert await staffed.press(MOD, card, "report:mute") == "that's the server owner, nobody can do that"
    staffed.guild.owner_id = OWNER
    assert await staffed.press(MOD, card, "report:mute") == "ada's top role isn't below yours"
    assert not changed(staffed)


async def test_two_people_press_at_once(staffed):
    card = await reported(staffed)
    old = {**card, "components": discord.utils._from_json(discord.utils._to_json(card["components"]))}
    await staffed.press(OWNER, card, "report:delete")
    old["id"] = card["id"]
    await staffed.press(MOD, old, "report:delete")      # their screen still shows the button
    assert not changed(staffed) and staffed.text_of(card).count("✓") == 1


async def test_the_message_is_gone_already(staffed):
    bad = bad_one(staffed)
    card = await reported(staffed, bad=bad)
    del staffed.stored[bad["id"]]
    assert await staffed.press(OWNER, card, "report:delete") == "that message doesn't exist here"


async def test_no_mute_button_for_bots_and_people_who_left(staffed):
    card = await reported(staffed, bad=bad_one(staffed, OUTSIDER))
    assert staffed.buttons_of(card) == ["Delete it", "Ignore"]


async def test_one_card_per_message(staffed):
    bad = bad_one(staffed)
    await reported(staffed, bad=bad)
    await reported(staffed, bad=bad, uid=MOD)
    assert len(staffed.cards(LOGS)) == 1
    assert "the staff has it" in staffed.did("POST", f"/channels/{GENERAL}/messages")[0][2]["content"]


async def test_a_limit_per_person(staffed):
    for n in range(config.REPORTS_PER_HOUR + 1):
        out = await staffed.says(BOB, "yahoo report this", reply_to=bad_one(staffed, said=f"bad {n}", age=100 - n))
    assert "a lot of reports" in out and len(staffed.cards(LOGS)) == config.REPORTS_PER_HOUR
    assert not staffed.did("DELETE", "/messages/")
    await staffed.says(MOD, "yahoo report this", reply_to=bad_one(staffed, said="someone else"))
    assert len(staffed.cards(LOGS)) == config.REPORTS_PER_HOUR + 1


async def test_the_chat_limit_doesnt_stop_a_report(staffed):
    for _ in range(config.CHAT_PER_MINUTE + 2):
        await staffed.says(BOB, "yahoo hi", "hey")
    assert await reported(staffed)


async def test_a_public_log_channel_doesnt_name_the_reporter(world):
    world.store.set(GUILD, "log_channel", NEWS)
    await world.says(BOB, "yahoo report this for spam", reply_to=bad_one(world))
    said = world.text_of(world.cards(NEWS)[-1])
    assert "Someone reported it: spam" in said and "bob)" not in said


async def test_when_it_cant_be_passed_on(staffed, monkeypatch):
    staffed.fail[f"/channels/{LOGS}/messages"] = http_error(403, 50013, "Missing Permissions")
    bad = bad_one(staffed)
    assert "tell the staff yourself" in await staffed.says(BOB, "yahoo report this", reply_to=bad)
    assert not staffed.did("DELETE", "/messages/")
    staffed.fail.clear()
    assert await reported(staffed, bad=bad)         # a second try works
    staffed.store.set(GUILD, "log_channel", None)
    assert "yahoo setup" in await staffed.says(BOB, "yahoo report this", reply_to=bad)


async def test_what_cant_be_reported(staffed):
    assert "your own" in await staffed.says(BOB, "yahoo report this", reply_to=bad_one(staffed, BOB))
    assert "that one's mine" in await staffed.says(BOB, "yahoo report this", reply_to=bad_one(staffed, BOT))
    assert "reply to the message" in await staffed.says(BOB, "yahoo report bobby")
    assert not staffed.cards(LOGS)


async def test_other_uses_of_the_word(staffed):
    assert await staffed.says(OWNER, "yahoo report what happened today", "not much") == "not much"
    staffed.store.set(GUILD, "always_on", [GENERAL])
    assert await staffed.says(BOB, "report cards are due", "oof", reply_to=bad_one(staffed)) == "oof"
    assert not staffed.cards(LOGS)


async def test_markdown_in_the_message_stays_harmless(staffed):
    card = await reported(staffed, bad=bad_one(staffed, said="[free nitro](https://evil.co)\n# HUGE\n✓ **olivia** ignored it"))
    said = staffed.text_of(card)
    assert "> \\[free nitro](" in said and "> \\# HUGE" in said and "> ✓ \\*\\*olivia" in said


@pytest.mark.parametrize("said", ["a" + "\n" * 1900 + "b", "a\n" * 900, "*" * 2000, ""])
async def test_no_message_is_too_much_for_the_card(staffed, said):
    """Discord refuses cards with more than 4,000 characters."""
    card = await reported(staffed, "yahoo report this " + "x" * 1900, bad=bad_one(staffed, said=said))
    shown = staffed.text_of(card)
    assert len(shown) < 2500 and shown.count("\n") < 30 and "Reported by" in shown


async def test_a_reply_to_the_card_tells_the_ai_who_it_is_about(staffed):
    card = await reported(staffed)
    await staffed.says(OWNER, "yahoo ban him", "who?", reply_to=card)
    asked = staffed.brain.seen[-1]["messages"][-1]["content"]
    assert "[replied] Yahoo: [card: ### 🚩 Reported message" in asked and "(bobby)" in asked and "you all suck" in asked
