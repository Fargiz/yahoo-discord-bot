import discord
import pytest

from conftest import ADMIN, BOB, BOBBY, GUILD, MOD, NEWS, OWNER, R, http_error, parts_of, said_in
from test_extras import do, posts, time_passes
from test_reports import LOGS, staffed  # noqa: F401
from yahoo import config

P = discord.Permissions


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(config, "COUNT_SECONDS", 0)


# Role buttons
async def role_card(world, **more):
    world.add_role(777, "Gamer", 1)
    world.add_role(778, "Artist", 1)
    assert "posted a card" in await do(world, "post_role_card", roles="Gamer|Artist", **more)
    return world.cards()[0]


async def test_pick_and_drop_a_role(world):
    card = await role_card(world)
    assert world.buttons_of(card) == ["Gamer", "Artist"]
    assert "you have **Gamer** now" in await world.press(BOB, card, "role:777")
    assert world.did("PUT", f"/members/{BOB}/roles/777")
    world.guild.get_member(BOB)._roles.add(777)
    assert "don't have **Gamer**" in await world.press(BOB, card, "role:777")
    assert world.did("DELETE", f"/members/{BOB}/roles/777")


async def test_only_one_at_a_time_leaves_other_roles_alone(world):
    card = await role_card(world, one_only=True, title="Pick one")
    assert "Pick one" in world.text_of(card) and "one of these at a time" in world.text_of(card)
    world.guild.get_member(BOB)._roles.add(777)
    assert "no longer Gamer" in await world.press(BOB, card, "role:778")
    assert [r[1].rsplit("/", 1)[1] for r in world.requests if r[0] == "DELETE"] == ["777"]


async def test_a_role_that_became_powerful_is_not_handed_out(world):
    card = await role_card(world)
    world.guild.get_role(777)._permissions = P(ban_members=True).value
    assert "can't hand that role out" in await world.press(BOB, card, "role:777")
    assert not world.did("PUT", "/roles/")


async def test_a_role_above_yahoo_or_gone_is_not_handed_out(world):
    card = await role_card(world)
    world.guild.get_role(777).position = 9
    del world.guild._roles[778]
    for role in ("777", "778"):
        assert "can't hand that role out" in await world.press(BOB, card, f"role:{role}")


async def test_what_may_be_on_a_role_card(world):
    assert "mod powers" in await do(world, "post_role_card", roles="Mod")
    out = await do(world, "post_role_card", roles="Member|Cook|Baker")
    assert "Cook" in out and "Baker" in out and "create_role" in out
    assert "isn't below" in await do(world, "post_role_card", roles="Admin")
    world.store.set(GUILD, "trusted_roles", [R["Member"]])
    assert "manage roles" in await do(world, "post_role_card", roles="Member", by=BOB)
    assert not world.cards()


async def test_role_card_can_be_undone_and_fits_many(world):
    for n in range(26):
        world.add_role(800 + n, f"r{n:02}", 1)
    assert "1 to 25" in await do(world, "post_role_card", roles="|".join(f"r{n:02}" for n in range(26)))
    assert "posted" in await do(world, "post_role_card", roles="|".join(f"r{n:02}" for n in range(25)))
    rows = [p for p in parts_of(world.cards()[0]["components"]) if p["type"] == 1]
    assert [len(r["components"]) for r in rows] == [5] * 5
    await do(world, "undo_last")
    assert world.did("DELETE", f"/messages/{world.cards()[0]['id']}")


async def test_discord_refusing_a_role_is_told(world):
    card = await role_card(world)
    world.fail["/roles/777"] = http_error(403)
    assert "refused" in await world.press(BOB, card, "role:777")


# The button on a giveaway
async def test_join_leave_and_win(world):
    await do(world, "start_giveaway", prize="Nitro", minutes=60)
    card = world.cards()[0]
    assert "you're in" in await world.press(BOB, card, "giveaway:join")
    assert "**Joined** · 1" in world.text_of(card) and world.buttons_of(card) == ["Join"]
    await world.press(BOBBY, card, "giveaway:join")
    assert "**Joined** · 2" in world.text_of(card)
    assert "you're out" in await world.press(BOBBY, card, "giveaway:join")
    assert "**Joined** · 1" in world.text_of(card)
    assert "your own giveaway" in await world.press(OWNER, card, "giveaway:join")
    await time_passes(world)
    assert f"<@{BOB}> won **Nitro**" in said_in(posts(world)[0])
    assert not world.buttons_of(card)


async def test_joining_after_the_end(world):
    await do(world, "start_giveaway", prize="Nitro", minutes=60)
    card = world.cards()[0]
    old = {**card, "components": [dict(p) for p in card["components"]]}
    await time_passes(world)
    assert "over" in await world.press(BOB, old, "giveaway:join")
    assert not world.store.entered(int(card["id"]))


async def test_cancelling_forgets_who_joined(world):
    await do(world, "start_giveaway", prize="Nitro", minutes=60)
    card = world.cards()[0]
    await world.press(BOB, card, "giveaway:join")
    await do(world, "cancel_scheduled", number=1)
    assert not world.store.entered(int(card["id"]))


async def test_old_entries_go_but_not_of_running_giveaways(world):
    world.store.enter(1000, BOB)
    world.store.enter(2000, BOB)
    world.store.set_timer(GUILD, "later:1", 5, "finish_giveaway", {"message": "2000"})
    world.store.drop_old_entries()
    assert not world.store.entered(1000) and world.store.entered(2000) == [BOB]


# Tickets
async def ticket_button(world):
    world.store.set(GUILD, "trusted_roles", [R["Mod"]])
    assert "put the ticket button" in await do(world, "set_tickets", on=True, by=ADMIN)
    return world.cards()[0]


@pytest.fixture
def admin_commands(world):
    config.OWNER_ID, before = ADMIN, config.OWNER_ID
    yield
    config.OWNER_ID = before


async def test_open_and_close_a_ticket(staffed, admin_commands):  # noqa: F811
    world = staffed
    button = await ticket_button(world)
    said = await world.press(BOB, button, "ticket:open")
    thread_id = next(iter(world.store.get(GUILD, "open_tickets").values()))
    assert f"<#{thread_id}>" in said
    made = world.did("POST", "/threads")[0][2]
    assert made["type"] == 12 and made["name"] == "ticket-bob"
    first, staff = [b for m, p, b, _ in world.requests if m == "POST" and p == f"/channels/{thread_id}/messages"]
    assert first["allowed_mentions"]["users"] == [BOB]
    assert set(staff["allowed_mentions"]["users"]) == {MOD, ADMIN}
    assert "opened a ticket" in posts(world, LOGS)[0]["content"]
    assert "already have one" in await world.press(BOB, button, "ticket:open")

    card = world.cards(thread_id)[0]
    assert "up to the staff" in await world.press(BOBBY, card, "ticket:close")
    await world.press(MOD, card, "ticket:close")
    assert "Closed by mia" in world.text_of(card) and not world.buttons_of(card)
    locked = next(b for m, p, b, _ in world.requests if m == "PATCH" and p == f"/channels/{thread_id}")
    assert locked["locked"] and locked["archived"]
    assert not world.store.get(GUILD, "open_tickets")


async def test_the_one_who_opened_it_can_close_it_and_there_is_a_limit(world, admin_commands):
    button = await ticket_button(world)
    for _ in range(config.TICKETS_PER_HOUR):
        await world.press(BOB, button, "ticket:open")
        thread_id = next(iter(world.store.get(GUILD, "open_tickets").values()))
        await world.press(BOB, world.cards(thread_id)[0], "ticket:close")
        assert not world.store.get(GUILD, "open_tickets")
    assert "a lot of tickets" in await world.press(BOB, button, "ticket:open")


async def test_a_ticket_that_could_not_be_opened(world, admin_commands):
    button = await ticket_button(world)
    world.fail["/threads"] = http_error(403)
    assert "didn't work" in await world.press(BOB, button, "ticket:open")
    assert not world.store.get(GUILD, "open_tickets")


async def test_turning_tickets_off_and_back_on(world, admin_commands):
    button = await ticket_button(world)
    assert "turned off tickets" in await do(world, "set_tickets", on=False, by=ADMIN)
    assert world.did("DELETE", f"/messages/{button['id']}")
    assert "aren't open here" in await world.press(BOB, button, "ticket:open")
    await do(world, "undo_last", by=ADMIN)
    assert world.store.get(GUILD, "tickets")["text"] in world.text_of(world.cards()[-1])
    assert "already off" in await do(world, "set_tickets", on=False, by=ADMIN) or not world.store.get(GUILD, "tickets")


async def test_no_note_about_tickets_in_a_public_log(world, admin_commands):
    world.store.set(GUILD, "log_channel", NEWS)
    button = await ticket_button(world)
    await world.press(BOB, button, "ticket:open")
    assert not posts(world, NEWS)


async def test_tickets_need_a_normal_channel(world, admin_commands):
    world.add_thread(888, "chat")
    assert "thread" in await do(world, "set_tickets", on=True, channel="chat", by=ADMIN)


async def test_tickets_without_the_permission_to_lock(world, admin_commands):
    for role in world.guild.me.roles:
        role._permissions &= ~(P(manage_threads=True).value | P(administrator=True).value)
    button = await ticket_button(world)
    assert "Manage Threads" in world.results[0]
    await world.press(BOB, button, "ticket:open")
    thread_id = next(iter(world.store.get(GUILD, "open_tickets").values()))
    await world.press(BOB, world.cards(thread_id)[0], "ticket:close")
    closed = next(b for m, p, b, _ in world.requests if m == "PATCH" and p == f"/channels/{thread_id}")
    assert closed["archived"] and "locked" not in closed
