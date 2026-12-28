"""Answering fast: one AI request for a plain command, and a second AI when the first is slow."""

import asyncio
import time

import pytest

from conftest import BOB, OWNER, http_error
from yahoo import ai, config
from yahoo.toolkit import TOOLS, words_of

MUTE = ("mute_member", {"member": "bob", "minutes": 10, "reply": "got him"})


# One request per command

async def test_a_plain_command_needs_one_request(world):
    out = await world.says(OWNER, "yahoo mute bob for 10 min", [MUTE], "never asked for")
    assert out == "got him\n-# ✓ muted bob for 10 min"
    assert world.brain.script == ["never asked for"]


async def test_past_commands_are_facts_and_not_examples(world):
    """With its old "got him" as the answer to an order, an AI may say such a thing again and do nothing."""
    await world.says(OWNER, "yahoo hi", "hey you")
    await world.says(OWNER, "yahoo mute bob for 10 min", [MUTE])
    await world.says(OWNER, "yahoo now him too", "who?")
    history, now = world.brain.seen[-1]["messages"][:-1], world.brain.seen[-1]["messages"][-1]["content"]
    assert [m["content"] for m in history] == ["olivia: yahoo hi", "hey you"]
    assert "did for them, oldest first:\n- olivia: yahoo mute bob for 10 min → muted bob for 10 min\n</CONTEXT>" in now
    await world.says(OWNER, "yahoo who", "him")
    assert [m["content"] for m in world.brain.seen[-1]["messages"]][2:4] == ["olivia: yahoo now him too", "who?"]


@pytest.mark.parametrize("said, calls", [
    ("hey yahoo, can you lock this channel pls?", [("lock_channel", {})]),
    ("yahoo ban bob for a day, he's spamming", [("ban_member", {"member": "bob", "minutes": 1440, "reason": "spamming"})]),
    ("yo yahoo mute bob for a lil bit real quick fam", [("mute_member", {"member": "bob"})]),
    ("yahoo make a poll: movie night, Dune or Up?", [("create_poll", {"question": "movie night", "options": "Dune|Up"})]),
    ("yahoo remind me in 20 min to check the oven",
     [("schedule_message", {"message": "check the oven", "who": "me", "minutes": 20})]),
    ("yahoo give bobby the Helper role for a week", [("give_role", {"member": "bobby", "role": "Helper", "minutes": 10080})]),
    ("yahoo do a Nitro giveaway for 2 days with 2 winners",
     [("start_giveaway", {"prize": "Nitro", "minutes": 2880, "winners": 2})]),
    ("yahoo turn off slowmode in #big-news", [("set_slowmode", {"seconds": 0, "channel": "#big-news"})]),
    (f"yahoo mute <@{BOB}> for 1h30m", [("mute_member", {"member": "bob", "minutes": 90, "channel": None})]),
    ("yahoo lock this & tell everyone to chill", [("lock_channel", {}), ("send_message", {"message": "everyone, chill"})]),
])
async def test_everything_they_asked_for_is_done(world, said, calls):
    script = [(name, {**args, "reply": "done"}) for name, args in calls]
    assert (await world.says(OWNER, said, script, "asked again")).startswith("done"), world.results


@pytest.mark.parametrize("said", [
    "yahoo mute bob for 10 min and tell everyone to chill",
    "yahoo mute bob mia",
    "yahoo mute bob 2pac",
    "yahoo mute bob lock the channel",
    "yahoo mute bob y avisa a mia",
    "yahoo mute them all",
    "yahoo mute bob, not mia",
    "yahoo mute bob and him",
    "yahoo mute bob then",
])
async def test_half_a_request_is_never_the_end(world, said):
    """The AI says it's finished after muting bob, but there may be more to do."""
    out = await world.says(OWNER, said, [MUTE], "now it is")
    assert out.startswith("now it is") and "got him" not in out
    assert "They haven't seen your reply yet." in world.results[-1]


async def test_the_rest_of_a_request_ends_it(world):
    out = await world.says(OWNER, "yahoo lock this and tell everyone to chill", [("lock_channel", {"reply": "locked"})],
                           [("send_message", {"message": "chill, everyone", "reply": "told them"})], "asked again")
    assert out.startswith("locked told them\n") and "✓ posted" in out


async def test_the_ai_still_explains_what_went_wrong(world):
    for mood in ({"reply": "gone"}, {"reply": ""}, {}):
        out = await world.says(OWNER, "yahoo kick zed", [("kick_member", {"member": "zed", **mood})], "who's zed?")
        assert out == "who's zed?"
    world.fail["/users/@me/channels"] = http_error(403, 50007, "Cannot send messages to this user")
    warn = [("warn_member", {"member": "bob", "reason": "spam", "reply": "warned him"})]
    out = await world.says(OWNER, "yahoo warn bob for spam", warn, "his DMs are closed")
    assert out.startswith("his DMs are closed") and "but" in world.results[-1]


async def test_a_no_needs_no_ai(world):
    """One AI answered it with "want me to go ahead?"."""
    kick = ("kick_member", {"member": "bob", "reply": "bye bob"})
    world.answer = False
    out = await world.says(OWNER, "yahoo kick bob", [kick], "want me to?")
    assert out == "okay, left it alone\n-# ✗ not done: you said no"
    world.answer = None
    out = await world.says(OWNER, "yahoo kick bob", [kick], "want me to?")
    assert out == "no answer, so i left it alone\n-# ✗ not done: nobody confirmed in time"
    assert world.brain.script == ["want me to?"]
    out = await world.says(OWNER, "yahoo kick bob and mute him", [kick, MUTE], "muted, but he stays")
    assert out == "muted, but he stays\n-# ✓ muted bob for 10 min\n-# ✗ not done: nobody confirmed in time"


async def test_the_ai_has_nothing_to_add(world):
    out = await world.says(OWNER, "yahoo get rid of bob for 10 min", [MUTE], "")
    assert out == "got him\n-# ✓ muted bob for 10 min"


@pytest.mark.parametrize("said, claim", [
    ("yahoo warn bob for being annoying af", "warned bob."),
    ("yahoo unlock this", "done, channel's open again."),
    ("yahoo silencia a bob", "listo\n-# ✓ muted bob for 10 min"),
])
async def test_claiming_isnt_doing(world, monkeypatch, said, claim):
    line = Line(monkeypatch, a=(0, claim), b=(0, ai.Step("", [ai.Call("1", *MUTE)])))
    monkeypatch.setattr(line.brain, "_next_step", lambda *_: asyncio.sleep(0, ai.Step("now it is")))
    monkeypatch.setattr(world.bot, "brain", line.brain)
    assert "✓ muted bob" in await world.says(OWNER, said) and line.asked == ["a", "b"]


@pytest.mark.parametrize("said, answer", [
    ("yahoo should i ban bob?", "nah, i'd have warned him first"),
    ("yahoo did you warn bob?", "yeah, warned him earlier"),
    ("yahoo mute bob", "which one, bob or bobby?"),
    ("yahoo nah don't mute bob", "say less, he's good"),
    ("yahoo i finally finished my homework", "nice, done and dusted"),
])
async def test_talking_isnt_claiming(world, monkeypatch, said, answer):
    line = Line(monkeypatch, a=(0, answer), b=(0, "asked again"))
    monkeypatch.setattr(world.bot, "brain", line.brain)
    assert await world.says(OWNER, said) == answer


async def test_looking_something_up_needs_an_answer(world):
    out = await world.says(OWNER, "yahoo mute bob", [("member_info", {"member": "bob"}), MUTE], "he joined in May")
    assert out.startswith("he joined in May")


async def test_undo_in_one_request(world):
    await world.says(OWNER, "yahoo lock this", [("lock_channel", {"reply": "locked"})])
    out = await world.says(OWNER, "yahoo undo that", [("undo_last", {"reply": "it's open again"})], "asked again")
    assert out.startswith("it's open again\n-# ✓ unlocked") and out.count("✓") == 1
    await world.says(OWNER, "yahoo post hi", [("send_message", {"message": "hi", "reply": "posted"})])
    out = await world.says(OWNER, "yahoo undo that", [("undo_last", {"reply": "gone"})], "that one stays")
    assert out.startswith("that one stays")


async def test_an_attachment_is_part_of_the_request(world):
    file = {"id": "1", "filename": "rules.txt", "size": 5, "url": "http://x", "proxy_url": "http://x", "content_type": "text/plain"}
    post = [("send_message", {"message": "here", "reply": "posted"})]
    assert (await world.says(OWNER, "yahoo post this here", post, "asked again")).startswith("posted")
    assert (await world.says(OWNER, "yahoo post this here", post, "i can't post files", attachments=[file])
            ).startswith("i can't post files")


def test_what_the_ai_is_told_about_actions():
    ban = TOOLS["ban_member"].schema["parameters"]
    assert ban["required"] == ["member", "reply"] and ban["properties"]["member"]["type"] == "string"
    assert ban["properties"]["minutes"]["type"] == ["integer", "null"]
    assert None in TOOLS["send_message"].schema["parameters"]["properties"]["ping"]["enum"]
    assert "reply" not in TOOLS["read_chat"].schema["parameters"]["properties"]
    assert "reply" not in TOOLS["ban_member"].params and "`reply`" in config.COMMANDS


def test_words():
    assert words_of("Bob’s 10min & cool_guy2 won't ✨Luna✨ 123456789012345678") == [
        "bob", "and", "cool", "guy2", "won't", "luna", "123456789012345678"]
    assert not words_of("5 10s 30secs 1h30m 2weeks 8pm 1st 2nd 3rd 24hrs 2026-12-29 8:30 2x 6mo")
    assert words_of("2pac 4real 50cent 3dprinter") == ["2pac", "4real", "50cent", "3dprinter"]


# A second AI when the first is slow

class Line:
    """AIs that answer after some time: {"name": (seconds, answer or error)}"""

    def __init__(self, monkeypatch, after=0.05, **ais):
        monkeypatch.setattr(config, "SLOW_AFTER", after)
        self.asked, self.dropped, self.ais = [], [], ais
        self.brain = ai.Brain([config.Provider(n, "k", "m", "http://x", vision=n.startswith("sees")) for n in ais])
        monkeypatch.setattr(self.brain, "open_chat", lambda p, *_: self.Chat(self, p.name))

    class Chat:
        def __init__(self, line, name):
            self.line, self.name = line, name

        async def step(self):
            self.line.asked.append(self.name)
            wait, answer = self.line.ais[self.name]
            try:
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                self.line.dropped.append(self.name)
                raise
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, ai.Step) else ai.Step(answer)

        def add_results(self, results): ...

    async def run(self, content="hi", runner=None):
        self.asked.clear(), self.dropped.clear()
        start = time.monotonic()
        try:
            return await self.brain.run("s", [{"role": "user", "content": content}], runner)
        finally:
            self.took = time.monotonic() - start
            await asyncio.sleep(0.01)       # lets the others notice that they were dropped


async def test_a_silent_ai_is_overtaken_and_then_asked_last(monkeypatch):
    line = Line(monkeypatch, after=0.2, a=(60, "a"), b=(0.02, "b"), c=(0, "c"))
    assert await line.run() == "b" and line.took < 1
    assert line.asked == ["a", "b"] and line.dropped == ["a"]
    assert await line.run() == "b" and line.asked == ["b"]          # no more waiting for the silent one
    line.brain.slow_until.clear()
    assert await line.run() == "b" and line.asked == ["a", "b"]


async def test_a_fast_ai_is_asked_alone(monkeypatch):
    line = Line(monkeypatch, after=0.3, a=(0.01, "a"), b=(0, "b"))
    assert await line.run() == "a" and line.asked == ["a"]


async def test_the_first_one_may_still_win(monkeypatch):
    line = Line(monkeypatch, a=(0.2, "a"), b=(60, "b"))
    assert await line.run() == "a" and line.dropped == ["b"]
    assert await line.run() == "a" and line.asked == ["a", "b"]     # b only came second, it isn't the slow one


async def test_a_failure_brings_in_the_next_one_at_once(monkeypatch):
    line = Line(monkeypatch, after=30, a=(0, ai.ProviderError("HTTP 429", 60)), b=(0, "b"))
    assert await line.run() == "b" and line.took < 1
    assert await line.run() == "b" and line.asked == ["b"]


async def test_a_late_failure_doesnt_stop_the_others(monkeypatch):
    line = Line(monkeypatch, a=(0.2, "a"), b=(0.01, ai.ProviderError("HTTP 500", 5)))
    assert await line.run() == "a" and line.asked == ["a", "b"]


async def test_only_one_of_them_acts(world, monkeypatch):
    """Both want to mute bob, and the slow one's answer must not count any more."""
    mute = ai.Step("", [ai.Call("1", *MUTE)])
    line = Line(monkeypatch, a=(0.6, mute), b=(0.02, mute))
    monkeypatch.setattr(world.bot, "brain", line.brain)
    assert (await world.says(OWNER, "yahoo mute bob for 10 min")).startswith("got him")
    await asyncio.sleep(0.65)
    assert len(world.did("PATCH", f"/members/{BOB}")) == 1 and line.dropped == ["a"]


async def test_a_picture_goes_to_those_who_can_see_it(monkeypatch):
    picture = [{"type": "text", "text": "look"}, {"type": "image", "media_type": "image/png", "data": "QQ=="}]
    line = Line(monkeypatch, blind=(0, "can't see it"), sees1=(0.2, "a cat"), sees2=(60, "?"))
    assert await line.run(picture) == "a cat" and line.asked == ["sees1", "sees2"]
    line.ais = {"blind": (0, "can't see it"), "sees1": (0, ai.ProviderError("x", 60)), "sees2": (0.1, ai.ProviderError("x", 60))}
    assert await line.run(picture) == "can't see it" and line.asked == ["sees1", "sees2", "blind"]


async def test_silence_after_only_looking_something_up(world, monkeypatch):
    """Nothing was changed yet, so another AI starts over. Without another one, the same is asked again."""
    monkeypatch.setattr(config, "ASK_AGAIN_AFTER", 0.05)
    look, asked = ai.Step("", [ai.Call("1", "member_info", {"member": "bob"})]), []

    class Chat:
        def __init__(self, name):
            self.name = name

        async def step(self):
            asked.append(self.name)
            if self.name == "a" and len(asked) == 2:
                await asyncio.sleep(60)
            return look if len(asked) == 1 else ai.Step("he's fine")

        def add_results(self, results): ...
    for names, expected in ("ab", ["a", "a", "b"]), ("a", ["a", "a", "a"]):
        asked.clear()
        brain = ai.Brain([config.Provider(n, "k", "m", "http://x") for n in names])
        monkeypatch.setattr(brain, "open_chat", lambda p, *_: Chat(p.name))
        monkeypatch.setattr(world.bot, "brain", brain)
        assert await world.says(OWNER, "yahoo who's bob?") == "he's fine" and asked == expected


async def test_silence_in_the_middle_of_a_command(world, monkeypatch):
    """Something was done already, so the same AI is asked again instead of another one."""
    monkeypatch.setattr(config, "ASK_AGAIN_AFTER", 0.05)
    steps = [ai.Step("", [ai.Call("1", "mute_member", {"member": "bob"})]), None, ai.Step("done, he's quiet")]

    class Chat:
        async def step(self):
            now = steps.pop(0)
            if now is None:
                await asyncio.sleep(60)
            return now

        def add_results(self, results): ...
    monkeypatch.setattr(world.brain, "open_chat", lambda *_: Chat())
    start = time.monotonic()
    out = await world.says(OWNER, "yahoo mute bob")
    assert out.startswith("done, he's quiet") and time.monotonic() - start < 2 and not steps
    assert len(world.did("PATCH", f"/members/{BOB}")) == 1


def test_the_order():
    """Two of Google's, then another company's, and the one with the fewest free requests after that."""
    names = [p.name for p in config.PROVIDERS]
    assert names[2] == "Groq" and names[-1] == "OpenRouter" and all(n.startswith("gemini") for n in names[:2] + names[3:-1])


async def test_everyone_silent(monkeypatch):
    monkeypatch.setattr(config, "STEP_TIMEOUT", 0.2)
    line = Line(monkeypatch, a=(60, "a"), b=(60, "b"))
    with pytest.raises(ai.AllProvidersFailed):
        await line.run()
    assert line.took < 1 and set(line.brain.ready_at) == {"a", "b"}
