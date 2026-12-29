import discord
import pytest

from conftest import BOB, GENERAL, GUILD, MOD, NEWS, OWNER, R, message, now_id, parts_of
from yahoo import setup_card
from yahoo.automod import RULES
from yahoo.toolkit import TOOLS

LOGS = 3 * 10**17 + 50


async def opened(world, uid=OWNER, said="yahoo setup"):
    await world.says(uid, said)
    return world.cards()[-1]


def picked(card, start):
    """What a menu shows as chosen."""
    menu = next(p for p in parts_of(card["components"]) if p.get("custom_id", "").startswith(start))
    if menu["type"] == 3:
        return [o["value"] for o in menu["options"] if o.get("default")]
    return [int(d["id"]) for d in menu.get("default_values", [])]


@pytest.mark.parametrize("said", ["yahoo setup", "Yahoo, set up!", "yahoo settings pls", "yahoo show your settings",
                                  "yahoo open the setup menu", "hey yahoo set yourself up", "yahoo help me set you up"])
def test_asking_for_the_card(said):
    assert setup_card.is_asked(said)


@pytest.mark.parametrize("said", ["yahoo set up a poll", "yahoo setup automod", "yahoo set up a role for bob",
                                  "yahoo what are your settings", "yahoo", "yahoo my phone settings are weird"])
def test_not_asking_for_the_card(said):
    assert not setup_card.is_asked(said)


async def test_opens_without_ai_and_fits(world):
    card = await opened(world)
    assert not world.brain.seen
    assert card["flags"] & 32768        # the kind of card that can hold text and menus together
    assert len(list(parts_of(card["components"]))) <= 40 and len(world.text_of(card)) <= 4000
    assert [p["type"] for p in parts_of(card["components"]) if p["type"] in (3, 6, 8)] == [8, 6, 8, 3]
    assert set(setup_card.RULE_LABELS) == set(RULES)
    assert all(tool in TOOLS for _, _, tool, _ in setup_card.PARTS.values())


async def test_picking_a_log_channel(world):
    world.add_channel(LOGS, "mod-log")
    card = await opened(world)
    assert picked(card, "setup:log") == []
    assert not await world.press(OWNER, card, "setup:log", LOGS)
    assert world.store.get(GUILD, "log_channel") == LOGS and picked(card, "setup:log") == [LOGS]
    assert "logging to" in world.did("POST", f"/channels/{LOGS}/messages")[0][2]["content"]
    assert not await world.press(OWNER, card, "setup:log")      # cleared
    assert world.store.get(GUILD, "log_channel") is None and picked(card, "setup:log") == []


async def test_picking_staff_roles_needs_no_second_yes(world):
    card = await opened(world)
    await world.press(OWNER, card, "setup:staff", R["Mod"], R["Helper"])
    assert world.store.get(GUILD, "trusted_roles") == [R["Helper"], R["Mod"]] and not world.asked
    await world.press(OWNER, card, "setup:staff", R["Mod"])
    assert world.store.get(GUILD, "trusted_roles") == [R["Mod"]] and picked(card, "setup:staff") == [R["Mod"]]


async def test_everyone_can_never_be_staff(world):
    card = await opened(world)
    assert "everyone role" in await world.press(OWNER, card, "setup:staff", GUILD)
    assert not world.store.get(GUILD, "trusted_roles") and picked(card, "setup:staff") == []


async def test_picking_a_welcome_channel_keeps_the_text(world):
    world.store.set(GUILD, "welcome", {"channel": GENERAL, "text": "hey {member}!"})
    card = await opened(world)
    assert picked(card, "setup:welcome") == [GENERAL]
    await world.press(OWNER, card, "setup:welcome", NEWS)
    assert world.store.get(GUILD, "welcome") == {"channel": NEWS, "text": "hey {member}!"}
    await world.press(OWNER, card, "setup:welcome")
    assert world.store.get(GUILD, "welcome") is None


async def test_picking_automod_rules(world):
    card = await opened(world)
    await world.press(OWNER, card, "setup:automod", "spam", "scams")
    assert world.store.get(GUILD, "automod") == {"spam": True, "scams": True}
    assert picked(card, "setup:automod") == ["spam", "scams"]
    await world.press(OWNER, card, "setup:automod", "scams", "raids")
    assert [r for r, on in world.store.get(GUILD, "automod").items() if on] == ["scams", "raids"]
    await world.press(OWNER, card, "setup:automod")
    assert not any(world.store.get(GUILD, "automod").values())
    before = len(world.store.recent_actions(GUILD, 50))
    await world.press(OWNER, card, "setup:automod", *RULES)
    assert all(world.store.get(GUILD, "automod").values())
    assert len(world.store.recent_actions(GUILD, 50)) == before + 1     # one line in the log, not five


async def test_a_refusal_is_told_and_the_menu_goes_back(world):
    world.guild.get_role(R["Admin"])._permissions = discord.Permissions(send_messages=True, view_channel=True).value
    card = await opened(world)
    old = [p["custom_id"] for p in parts_of(card["components"]) if "custom_id" in p]
    said = await world.press(OWNER, card, "setup:automod", "spam")
    assert said == "you don't have the 'manage messages' permission"
    assert not world.store.get(GUILD, "automod") and picked(card, "setup:automod") == []
    assert not set(old) & {p["custom_id"] for p in parts_of(card["components"]) if "custom_id" in p}


async def test_only_the_one_who_opened_it(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    card = await opened(world)
    assert "not your call" in await world.press(MOD, card, "setup:welcome", NEWS)
    assert not world.store.get(GUILD, "welcome")


async def test_staff_only_gets_the_menus_they_can_use(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    world.guild.get_role(R["Mod"])._permissions |= discord.Permissions(manage_guild=True).value
    card = await opened(world, MOD)
    ids = [p["custom_id"].split(":")[1] for p in parts_of(card["components"]) if "custom_id" in p]
    assert ids == ["welcome", "check", "done"]
    assert f"<@&{R['Mod']}>" in world.text_of(card)
    assert not await world.press(MOD, card, "setup:welcome", NEWS)
    assert world.store.get(GUILD, "welcome")["channel"] == NEWS
    # A made-up press of a menu they don't have
    card["components"][0]["components"][-1]["components"][0]["custom_id"] = f"setup:staff:{MOD}:1"
    card["components"][0]["components"][-1]["components"][0]["type"] = 6
    assert "aren't allowed" in await world.press(MOD, card, "setup:staff", R["Helper"])
    assert world.store.get(GUILD, "trusted_roles") == [R["Mod"]]
    world.store.set(GUILD, "trusted_roles", [])     # not staff any more
    assert "not your call" in await world.press(MOD, await opened(world), "setup:check")


async def test_members_cant_open_it(world):
    assert "only the people who run this server" in await world.says(BOB, "yahoo setup")
    assert not world.cards()


async def test_done_closes_it(world):
    world.store.set(GUILD, "log_channel", NEWS)
    card = await opened(world)
    await world.press(OWNER, card, "setup:done")
    assert not [p for p in parts_of(card["components"]) if "custom_id" in p]
    assert f"**📋 Log channel** · <#{NEWS}>" in world.text_of(card)


async def test_undo_takes_back_what_the_card_did(world):
    card = await opened(world)
    await world.press(OWNER, card, "setup:welcome", NEWS)
    await world.says(OWNER, "yahoo undo that", [("undo_last", {"reply": "ok"})], "ok")
    assert not world.store.get(GUILD, "welcome")


# What's in the way

async def test_nothing_in_the_way(world):
    assert "Nothing's in my way" in world.text_of(await opened(world))


async def test_ordinary_roles_above(world):
    world.add_role(4 * 10**17 + 20, "Artist", 6)
    world.add_role(4 * 10**17 + 21, "Boss", 7, discord.Permissions(kick_members=True))
    said = world.text_of(await opened(world))
    assert "above mine" in said and f"<@&{4 * 10**17 + 20}>" in said and f"<@&{4 * 10**17 + 21}>" not in said


async def test_missing_permissions_and_check_again(world):
    mine = world.guild.get_role(R["Yahoo"])
    mine._permissions = discord.Permissions.all().value & ~discord.Permissions(administrator=True, ban_members=True).value
    card = await opened(world)
    assert "I'm missing permissions: ban members." in world.text_of(card)
    mine._permissions = discord.Permissions.all().value
    await world.press(OWNER, card, "setup:check")
    assert "Nothing's in my way" in world.text_of(card)


async def test_channels_only_yahoo_cant_write_in(world):
    world.guild.get_role(R["Yahoo"])._permissions = discord.Permissions.all().value & ~8
    world.add_channel(LOGS, "art", rules=[{"id": str(R["Yahoo"]), "type": 0, "allow": "0", "deny": "2048"}])
    world.add_channel(LOGS + 1, "rules", rules=[{"id": str(GUILD), "type": 0, "allow": "0", "deny": "2048"}])
    said = world.text_of(await opened(world))
    assert f"but I can't: <#{LOGS}>." in said and f"<#{LOGS + 1}>" not in said


async def test_a_log_channel_members_can_read(world):
    world.store.set(GUILD, "log_channel", NEWS)
    assert "`yahoo make big-news private`" in world.text_of(await opened(world))
    world.add_channel(LOGS, "mod-log", rules=[{"id": str(GUILD), "type": 0, "allow": "0", "deny": "1024"}])
    world.store.set(GUILD, "log_channel", LOGS)
    assert "Nothing's in my way" in world.text_of(await opened(world))


async def test_same_highest_role(world):
    world.guild.get_member(BOB)._roles.add(R["Yahoo"])
    assert f"My highest role is also theirs, so I can't act on them: <@{BOB}>." in world.text_of(await opened(world))


async def test_a_long_list_stays_short(world):
    for n in range(40):
        world.add_role(4 * 10**17 + 100 + n, f"Color {n}", 10 + n)
    card = await opened(world)
    assert "and 34 more" in world.text_of(card) and len(world.text_of(card)) <= 4000


async def test_in_dms(world):
    dm = discord.DMChannel(me=world.bot.user, state=world.bot._connection, data={"id": "5", "type": 1, "recipients": []})
    data = {k: v for k, v in message(now_id(), OWNER, "yahoo setup", cid=5).items() if k not in ("guild_id", "member")}
    await world.bot.on_message(discord.Message(state=world.bot._connection, channel=dm, data=data))
    assert "in your server" in world.did("POST", "/channels/5/messages")[0][2]["content"]
