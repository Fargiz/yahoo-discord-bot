import pytest

from conftest import BOB, GUILD, MOD, OWNER, parts_of
from yahoo import config, privacy


@pytest.mark.parametrize("said", ["yahoo delete my data", "Yahoo, please erase all my personal data!", "yahoo forget me",
                                  "yahoo forget everything about me", "yahoo can you delete my info",
                                  "yahoo delete everything you know about me", "yahoo i want you to delete my data now"])
def test_asking(said):
    assert privacy.is_asked(said)


@pytest.mark.parametrize("said", ["yahoo delete my messages", "yahoo delete my data channel", "yahoo delete the data role",
                                  "yahoo forget this chat", "yahoo delete bob's data", "yahoo clear my warnings",
                                  "yahoo don't delete my data", "yahoo"])
def test_not_asking(said):
    assert not privacy.is_asked(said)


async def fill(world):
    store = world.store
    for who in (BOB, MOD):
        store.remember("ch_1", who, "hi", "yo")
        store.enter(5, who)
        store.warn(GUILD, who, OWNER, "spam")
    store.remember(f"dm_{BOB}", BOB, "secret", "ok")
    for n, (by, to) in enumerate([(BOB, BOB), (BOB, "nobody"), (OWNER, BOB)], 1):
        store.set_timer(GUILD, f"later:{n}", 5, "post_scheduled", {"by": str(by), "who": str(to), "number": n})


async def test_everything_of_theirs_goes_and_nothing_else(world):
    await fill(world)
    said = await world.says(BOB, "yahoo delete my data")
    assert world.asked == [BOB] and not world.brain.seen
    assert "**Chat messages** · 4" in said and "**Reminders** · 1" in said and "**Giveaway entries** · 1" in said
    store = world.store
    assert not store.recall(f"dm_{BOB}", 9) and len(store.recall("ch_1", 9)) == 2
    assert store.entered(5) == [MOD] and [t["number"] for t in store.scheduled(GUILD)] == [2, 3]
    assert len(store.warnings(GUILD, BOB)) == 1


async def test_saying_no_keeps_it(world):
    await fill(world)
    world.answer = False
    await world.says(BOB, "yahoo delete my data")
    assert world.store.entered(5) == [BOB, MOD] and world.store.recall(f"dm_{BOB}", 9)


async def test_links_under_help(world, monkeypatch):
    def urls():
        return [p["url"] for p in parts_of(world.cards()[-1]["components"]) if p.get("url")]
    await world.says(OWNER, "yahoo help")
    assert not urls()
    monkeypatch.setattr(config, "LINKS", [("Support", "💬", "https://a.example/"), ("Terms", "📋", "https://b.example/")])
    for who in (OWNER, BOB):
        await world.says(who, "yahoo help")
        assert urls() == ["https://a.example/", "https://b.example/"]
    await world.press(OWNER, next(c for c in world.cards() if "Pick a topic" in world.text_of(c)
                                  and len([p for p in parts_of(c["components"]) if p.get("url")]) == 2), "help:", 1)
