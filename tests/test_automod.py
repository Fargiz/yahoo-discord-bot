import datetime
from types import SimpleNamespace

import discord
import pytest

from conftest import BOB, BOBBY, GENERAL, GUILD, MOD, OWNER, R, message, now_id
from yahoo import config
from yahoo.automod import scam

ALL_ON = {"spam": True, "scams": True, "invites": True, "raids": True, "warnings": True}


@pytest.fixture
def on(world):
    world.store.set(GUILD, "automod", ALL_ON)
    return world


def deleted(world):
    return len([r for r in world.requests if r[0] == "DELETE" and "/messages/" in r[1]])


def mutes(world):
    return [b for m, p, b, _ in world.requests if m == "PATCH" and "/members/" in p and "communication_disabled_until" in b]


@pytest.mark.parametrize("text", [
    "https://dlscord.com/nitro", "free nitro https://abc.ru/x", "claim your steam gift https://foo.bar",
    "https://steamcomunity.com/gift", "[https://steamcommunity.com/gift/50](https://evil.co)", "https://disc0rd.gift/abc"])
def test_scams(text):
    assert scam(text)


@pytest.mark.parametrize("text", [
    "https://discord.com/x", "https://discords.com/bots", "https://discard.tech", "free pizza https://pizza.com",
    "free nitro lol", "https://steamcommunity.com/id/me gift", "[docs](https://github.com/a)", "https://[bad",
    "https://discordpy.readthedocs.io", "free gift ideas https://youtube.com/watch?v=1", "https://disco.com",
    "get crypto news https://coindesk.com", "[discord.com](https://discord.com/a)"])
def test_not_scams(text):
    assert not scam(text)


async def test_off_until_turned_on(world):
    await world.says(BOB, "free nitro https://abc.ru")
    assert not deleted(world)
    await world.says(OWNER, "yahoo turn on automod", [("set_automod", {"rule": "all", "on": True})], "done")
    assert "ERROR" not in world.results[0]
    await world.says(BOB, "free nitro https://abc.ru")
    assert deleted(world) == 1
    await world.says(OWNER, "yahoo scams off", [("set_automod", {"rule": "scams", "on": False})], "done")
    await world.says(BOB, "free nitro https://abc.ru")
    assert not deleted(world)
    assert world.store.get(GUILD, "automod")["spam"]


async def test_turning_on_needs_manage_server(world, monkeypatch):
    world.guild.get_role(R["Admin"])._permissions = discord.Permissions(
        manage_messages=True, moderate_members=True, send_messages=True, view_channel=True).value
    for call in (("set_automod", {"rule": "all", "on": True}), ("ignore_channel", {"ignored": True}),
                 ("set_warning_step", {"warnings": 2, "mute_minutes": 5})):
        await world.says(OWNER, "yahoo do it", [call], "no")
        assert "manage server" in world.results[0]
    assert not world.store.get(GUILD, "automod")


async def test_first_time_removed_then_muted_longer(on):
    said = await on.says(BOB, "yahoo free nitro https://abc.ru", "should not answer")
    assert "next time is a mute" in said and deleted(on) == 1 and not mutes(on)
    lengths = []
    for _ in range(2):
        await on.says(BOB, "free nitro https://abc.ru")
        until = datetime.datetime.fromisoformat(mutes(on)[0]["communication_disabled_until"])
        lengths.append(round((until - discord.utils.utcnow()).total_seconds() / 60))
    assert lengths == list(config.STRIKE_MUTES[:2])
    assert any("deleted 1 message by bob: a scam link" in a["summary"] for a in on.store.recent_actions(GUILD, 9))


async def test_mods_and_ignored_channels_are_left_alone(on):
    for who in (OWNER, MOD):
        await on.says(who, "free nitro https://abc.ru", "hm")
        assert not deleted(on)
    await on.says(OWNER, "yahoo ignore here", [("ignore_channel", {"ignored": True})], "ok")
    await on.says(BOB, "free nitro https://abc.ru")
    assert not deleted(on)


async def test_flood_and_repeats(on):
    for n in range(config.FLOOD_MESSAGES - 1):
        await on.says(BOB, f"message {n}")
        assert not deleted(on)
    await on.says(BOB, "one more")
    assert deleted(on) == config.FLOOD_MESSAGES
    for _ in range(2):
        await on.says(BOBBY, "buy my thing")
        assert not deleted(on)
    await on.says(BOBBY, "Buy  my thing")
    assert deleted(on) == 3


async def test_short_replies_are_not_repeats(on):
    for _ in range(3):
        await on.says(BOB, "lol")
        assert not deleted(on)


async def test_fake_everyone_ping_with_link(on):
    await on.says(BOB, "@everyone look https://abc.ru")
    assert deleted(on) == 1


async def test_only_foreign_invites_go(on, monkeypatch):
    async def fetch_invite(code, **_):
        if code == "gone":
            raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "unknown")
        if code == "broken":
            raise discord.HTTPException(SimpleNamespace(status=500, reason="x"), "oops")
        return SimpleNamespace(guild=SimpleNamespace(id=GUILD if code == "ours" else 1))
    monkeypatch.setattr(on.bot, "fetch_invite", fetch_invite)
    for code, count in (("ours", 0), ("broken", 0), ("other", 1), ("gone", 1)):
        await on.says(BOB, f"join discord.gg/{code}")
        assert deleted(on) == count, code


async def test_edited_in_scam(on):
    ch = on.guild.get_channel(GENERAL)
    before, after = (discord.Message(state=on.bot._connection, channel=ch, data={
        **message(now_id(), BOB, t), "edited_timestamp": "2026-01-01T00:00:00+00:00"})
        for t in ("hello", "free nitro https://abc.ru"))
    on.requests.clear()
    await on.bot.on_raw_message_edit(SimpleNamespace(cached_message=before, message=after))
    assert deleted(on) == 1


async def test_a_bug_in_automod_does_not_stop_answers(on, monkeypatch):
    monkeypatch.setattr("yahoo.automod.scam", lambda text: 1 / 0)
    assert await on.says(BOB, "yahoo hi", "hi") == "hi"


async def test_raid_alert_once(on):
    on.store.set(GUILD, "log_channel", GENERAL)

    def join(days):
        return SimpleNamespace(guild=on.guild, bot=False, pending=True,
                               created_at=discord.utils.utcnow() - datetime.timedelta(days=days))
    for _ in range(config.RAID_NEW_ACCOUNTS - 1):
        await on.bot.on_member_join(join(1))
        await on.bot.on_member_join(join(900))
    assert not on.requests
    for _ in range(4):
        await on.bot.on_member_join(join(1))
    cards = [(p, b["embeds"][0]) for m, p, b, _ in on.requests if m == "POST" and "/messages" in p]
    assert len(cards) == 2 and all("raid" in c["title"] for _, c in cards)
    assert "yahoo pause invites" in cards[0][1]["fields"][2]["value"]


async def test_warning_steps(on):
    warn = [("warn_member", {"member": "bob", "reason": "rude"})]
    for _ in range(2):
        await on.says(OWNER, "yahoo warn bob", warn, "ok")
        assert not mutes(on)
    await on.says(OWNER, "yahoo warn bob", warn, "ok")
    assert mutes(on) and "muted them for 1 hour" in on.results[0]
    await on.says(OWNER, "yahoo", [("set_warning_step", {"warnings": 4, "mute_minutes": 5})], "ok")
    assert "4 warnings = muted for 5 min" in on.results[0]
    await on.says(OWNER, "yahoo warn bob", warn, "ok")
    assert "muted them for 5 min" in on.results[0]
    await on.says(OWNER, "yahoo", [("set_automod", {"rule": "warnings", "on": False})], "ok")
    await on.says(OWNER, "yahoo warn bob", warn, "ok")
    assert not mutes(on)


async def test_pause_invites(on):
    await on.says(OWNER, "yahoo pause invites", [("pause_invites", {"on": True, "minutes": 30})], "ok")
    body = next(b for m, p, b, _ in on.requests if "incident-actions" in p)
    assert body["invites_disabled_until"]
    assert "paused invites for 30 min" in on.results[0]
    await on.says(OWNER, "yahoo what are your settings", [("show_settings", {})], "ok")
    assert "scam links" in on.results[0] and "3 warnings = muted for 1 hour" in on.results[0]
