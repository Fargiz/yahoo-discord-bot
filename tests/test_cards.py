import json

import discord

from conftest import BOB, GENERAL, OWNER, http_error, message, now_id, parts_of, said_in
from test_extras import do, posts, time_passes
from yahoo import cards, emojis


def shown(view):
    return said_in({"components": view.to_components()})


async def test_no_card_has_a_colour_and_buttons_sit_inside_under_a_line(world):
    world.answer = None
    await world.says(OWNER, "yahoo help")
    await world.says(OWNER, "yahoo setup")
    await world.says(OWNER, "yahoo ban bob", [("ban_member", {"member": "bob"})], "ok")
    await do(world, "start_giveaway", prize="Nitro", minutes=60)
    made = world.cards()
    assert len(made) >= 4
    for card in made:
        assert len(card["components"]) == 1 and not card["components"][0].get("accent_color")
        kinds = [p["type"] for p in card["components"][0]["components"]]
        if any(p["type"] == 2 for p in parts_of(card["components"])):
            assert kinds[-2:] == [14, 1]


async def test_own_emojis_only_where_the_code_puts_them(own_emojis):
    ours = f"<:yh_party:{own_emojis['yh_party']}>"
    assert emojis.brand("## 🎉 a 🎉 prize\n**🎉 x**\n> 🎉 quoted") == f"## {ours} a 🎉 prize\n**{ours} x**\n> 🎉 quoted"
    assert emojis.emoji("🎉").id == own_emojis["yh_party"]
    assert emojis.OURS.sub("", emojis.brand("## 🎉 Nitro")) == "## Nitro"


async def test_normal_emojis_until_the_own_ones_are_there():
    assert "## 🎉 Nitro" in shown(cards.card("🎉 Nitro")) and emojis.emoji("🎉") == "🎉"


async def test_every_drawing_is_used_by_the_swap_list():
    assert {f.stem for f in emojis.ART.glob("*.png")} == set(emojis.SWAP.values())


async def test_a_long_card_is_shortened_after_a_whole_line(own_emojis):
    view = cards.card("🎉 Long", "\n".join(f"line {n}" for n in range(900)), fields=[("Last", "x")], footer="end")
    said = shown(view)
    assert len(said) <= 4000 and "\n…\n-# end" in said
    assert len(shown(cards.card(text="x" * 9000))) <= 4000


async def test_upload_only_sends_what_is_missing(monkeypatch, tmp_path):
    sent = []

    class Client:
        async def fetch_application_emojis(self):
            return [discord.Object(1), discord.Object(2)]

        async def create_application_emoji(self, name, image):
            sent.append(name)
            return discord.Object(100 + len(sent))
    there = [type("E", (), {"name": "yh_ok", "id": 7}), type("E", (), {"name": "other", "id": 8})]

    async def fetch(_self):
        return there
    monkeypatch.setattr(Client, "fetch_application_emojis", fetch)
    monkeypatch.setattr(emojis, "IDS", {"old": 1})
    monkeypatch.setattr(emojis, "SAVED", tmp_path / "ids.json")
    await emojis.upload(Client())
    assert "yh_ok" not in sent and len(sent) == len(set(emojis.SWAP.values())) - 1
    assert emojis.IDS["yh_ok"] == 7 and set(emojis.IDS) == set(emojis.SWAP.values())
    assert json.loads((tmp_path / "ids.json").read_text()) == emojis.IDS


async def test_no_emojis_is_no_problem(monkeypatch):
    class Client:
        async def fetch_application_emojis(self):
            raise http_error(503)
    monkeypatch.setattr(emojis, "IDS", {"yh_ok": 7})
    await emojis.upload(Client())
    assert emojis.IDS == {"yh_ok": 7}


async def test_a_giveaway_with_own_emojis_can_be_read_again(world, own_emojis):
    await do(world, "start_giveaway", prize="Nitro\n🎉 x", minutes=60)
    card = world.cards()[0]
    assert said_in(card).startswith(f"## <:yh_party:{own_emojis['yh_party']}> Nitro 🎉 x\nReact with 🎉 to join.")
    card["reactions"] = [{"emoji": {"id": None, "name": "🎉"}, "count": 2, "me": True, "me_burst": False,
                          "burst_colors": [], "count_details": {"burst": 0, "normal": 2}}]
    world.entrants = [BOB]
    await time_passes(world)
    assert f"<@{BOB}> won" in said_in(posts(world)[0])
    card["components"] = next(b for m, _, b, _ in world.requests if m == "PATCH")["components"]
    assert "nobody else" in await do(world, "reroll_giveaway", message="replied", reply_to=card)


async def test_a_reminder_pings_only_that_person(world):
    await do(world, "schedule_message", message="drink water @everyone", who="me", minutes=5)
    await time_passes(world)
    sent = posts(world)[0]
    assert said_in(sent) == f"## ⏰ Reminder\n<@{OWNER}> drink water @everyone"
    assert sent["allowed_mentions"]["users"] == [OWNER] and "everyone" not in sent["allowed_mentions"].get("parse", [])


async def test_a_warning_is_a_card(world):
    await do(world, "warn_member", member="bob", reason="spam\n" * 900)
    sent = next(b for m, p, b, _ in world.requests if m == "POST" and "/messages" in p and "a warning" in said_in(b))
    assert "**Server** · " in said_in(sent) and "**Reason** · spam" in said_in(sent) and len(said_in(sent)) <= 4000


async def test_what_the_ai_reads_has_no_emoji_codes(world, own_emojis):
    world.answer = None
    await world.says(OWNER, "yahoo ban bob", [("ban_member", {"member": "bob"})], "ok")
    question = next(c for c in world.cards() if "Are you sure" in said_in(c))
    await world.says(OWNER, "yahoo what was that", "a question", reply_to={**message(now_id(1), BOB, "", cid=GENERAL), **question})
    assert "<:yh_" not in world.brain.seen[-1]["messages"][-1]["content"]
