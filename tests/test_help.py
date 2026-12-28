import discord
import pytest

from conftest import BOB, GENERAL, GUILD, MOD, OWNER, R
from yahoo import help as helping
from yahoo.toolkit import TOOLS


def card(world):
    return next((b["embeds"][0] for m, p, b, _ in world.requests
                 if m == "POST" and p == f"/channels/{GENERAL}/messages" and b.get("embeds")), None)


def test_every_command_is_in_the_help():
    listed = " ".join(s[3] for s in helping.SECTIONS).split()
    assert sorted(listed) == sorted(t.name for t in TOOLS.values() if not t.hidden)
    owner = {name for s in helping.SECTIONS if s[4] for name in s[3].split()}
    assert owner == {t.name for t in TOOLS.values() if t.owner_only}


@pytest.mark.parametrize("said", ["yahoo help", "Yahoo, help!", "hey yahoo what can you do?", "yahoo commands", "help yahoo",
                                  "yahoo show me your commands", "yahoo list all commands", "yahoo help pls",
                                  "yahoo list everything you can do", "yahoo show the help menu"])
def test_asking_for_help(said):
    assert helping.is_question(said)


@pytest.mark.parametrize("said", ["yahoo help me", "yahoo i need help", "yahoo help bob with roles", "yahoo", "yahoo hi",
                                  "yahoo what can you do about bob", "yahoo delete the help channel"])
def test_not_asking_for_help(said):
    assert not helping.is_question(said)


async def test_card_fits_and_needs_no_ai(world):
    await world.says(OWNER, "yahoo help")
    assert not world.brain.seen
    shown = card(world)
    assert len(shown["fields"]) == len(helping.SECTIONS)
    assert all(len(f["value"]) <= 1024 for f in shown["fields"])
    assert len(helping.card(True, True, True)) <= 6000


async def test_people_see_what_they_can_use(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    await world.says(MOD, "yahoo help")
    names = [f["name"] for f in card(world)["fields"]]
    assert any("People" in n for n in names) and not any("Setup" in n or "Protection" in n for n in names)
    await world.says(BOB, "yahoo help")
    assert not card(world).get("fields") and "chat with me" in card(world)["description"]


async def test_plain_text_where_cards_are_not_allowed(world):
    world.guild.get_role(R["Yahoo"])._permissions = discord.Permissions(send_messages=True, view_channel=True).value
    out = await world.says(OWNER, "yahoo help")
    assert not card(world) and "**👤 People**" in out and len(out) <= 2000
