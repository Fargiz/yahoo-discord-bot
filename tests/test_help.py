import pytest

from conftest import BOB, GUILD, MOD, OWNER, R, parts_of
from yahoo import help as helping
from yahoo.toolkit import TOOLS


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


async def test_card_fits_and_needs_no_ai(world, own_emojis):
    said = await world.says(OWNER, "yahoo help")
    assert not world.brain.seen
    assert all(covers in said for _, covers, *_ in helping.SECTIONS) and "…" not in said


async def test_every_example_has_its_own_box_to_copy(world, own_emojis):
    await world.says(OWNER, "yahoo help")
    card = world.cards()[-1]
    for n, (heading, _, examples, *_) in enumerate(helping.SECTIONS):
        assert not await world.press(OWNER, card, "help:", n)
        said = world.text_of(card)
        assert heading.split(" ", 1)[1] in said and said.count("```") == 2 * len(examples) and "…" not in said
        menu = next(p for p in parts_of(card["components"]) if p["type"] == 3)
        assert [o["value"] for o in menu["options"] if o.get("default")] == [str(n)]
    await world.press(OWNER, card, "help:", 1)
    assert "-# as a reply\n```\nyahoo delete that\n```" in world.text_of(card)
    await world.press(OWNER, card, "help:", "all")
    assert "Pick a topic" in world.text_of(card)


async def test_only_the_one_who_asked_can_use_the_menu(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    await world.says(OWNER, "yahoo help")
    card = world.cards()[-1]
    assert "open your own" in await world.press(MOD, card, "help:", 0)
    assert "Pick a topic" in world.text_of(card)


async def test_people_see_what_they_can_use(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    said = await world.says(MOD, "yahoo help")
    assert "**👤 People**" in said and "Setup" not in said and "Protection" not in said
    card = world.cards()[-1]
    owners = next(n for n, s in enumerate(helping.SECTIONS) if s[4])
    await world.press(MOD, card, "help:", owners)       # not in their menu
    assert "Pick a topic" in world.text_of(card)
    world.store.set(GUILD, "trusted_roles", [])
    await world.press(MOD, card, "help:", 0)            # not staff any more
    assert "chat with me" in world.text_of(card)
    said = await world.says(BOB, "yahoo help")
    assert "People" not in said and "```\nyahoo report this\n```" in said
