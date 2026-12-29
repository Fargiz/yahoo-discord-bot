"""A pretend Discord server built from real discord.py objects. Only the network is faked,
so wrong method names or arguments still fail the tests."""

import asyncio
import datetime
import json

import discord
import pytest
from discord.webhook.async_ import AsyncWebhookAdapter

from yahoo import config, emojis, toolkit
from yahoo.ai import Brain, Call, Step
from yahoo.bot import Yahoo
from yahoo.storage import Storage

BOT, OWNER, MOD, BOB, BOBBY, ADMIN, OUTSIDER = (10**17 + n for n in range(1, 8))
GUILD, GENERAL, NEWS = 2 * 10**17, 3 * 10**17, 3 * 10**17 + 1
R = {n: 4 * 10**17 + i for i, n in enumerate(["Member", "Helper", "Mod", "Yahoo", "Admin"], 1)}
P = discord.Permissions


def now_id(age_seconds=0, bump=0):
    at = discord.utils.utcnow() - datetime.timedelta(seconds=age_seconds)
    return discord.utils.time_snowflake(at) + bump


def user(uid, name):
    return {"id": str(uid), "username": name, "discriminator": "0", "avatar": None, "global_name": None}


NAMES = {BOT: "Yahoo", OWNER: "olivia", MOD: "mia", BOB: "bob", BOBBY: "bobby", ADMIN: "ada", OUTSIDER: "gone"}
ROLES_OF = {BOT: ["Yahoo"], OWNER: ["Admin"], MOD: ["Mod"], BOB: ["Member"], BOBBY: [], ADMIN: ["Admin"]}


def member(uid):
    return {"user": user(uid, NAMES[uid]), "roles": [str(R[r]) for r in ROLES_OF[uid]], "nick": None,
            "joined_at": "2024-01-01T00:00:00+00:00", "deaf": False, "mute": False, "flags": 0}


def role(name, rid, pos, perms):
    return {"id": str(rid), "name": name, "position": pos, "permissions": str(perms.value), "color": 0,
            "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None},
            "hoist": False, "managed": False, "mentionable": False, "flags": 0}


def channel(cid, name, pos):
    return {"id": str(cid), "name": name, "type": 0, "position": pos, "permission_overwrites": [],
            "nsfw": False, "parent_id": None, "topic": None, "rate_limit_per_user": 0}


def thread(tid, name, kind=11, archived=False):
    return {"id": str(tid), "name": name, "type": kind, "guild_id": str(GUILD), "parent_id": str(GENERAL),
            "owner_id": str(BOB), "message_count": 1, "member_count": 1, "rate_limit_per_user": 0, "flags": 0,
            "thread_metadata": {"archived": archived, "auto_archive_duration": 1440, "locked": False,
                                "archive_timestamp": "2026-01-01T00:00:00+00:00"}}


def rule(target, allow=(), deny=(), kind=0):
    """Who may do what in one channel. kind 0 is a role, 1 a member."""
    return {"id": str(target), "type": kind, "allow": str(P(**dict.fromkeys(allow, True)).value),
            "deny": str(P(**dict.fromkeys(deny, True)).value)}


def http_error(status, code=0, text="oops"):
    kind = {403: discord.Forbidden, 404: discord.NotFound}.get(
        status, discord.DiscordServerError if status >= 500 else discord.HTTPException)
    return kind(type("Resp", (), {"status": status, "reason": text})(), {"code": code, "message": text})


MOD_PERMS = P(manage_messages=True, moderate_members=True, manage_roles=True)
ALL = P.all()
GUILD_DATA = lambda: {  # noqa: E731
    "id": str(GUILD), "name": "Test", "owner_id": str(ADMIN), "member_count": 6, "features": [], "emojis": [],
    "stickers": [], "verification_level": 0, "default_message_notifications": 0, "explicit_content_filter": 0,
    "mfa_level": 0, "premium_tier": 0, "nsfw_level": 0, "system_channel_flags": 0, "preferred_locale": "en-US",
    "roles": [role("@everyone", GUILD, 0, P(view_channel=True, send_messages=True, read_message_history=True)),
              role("Member", R["Member"], 1, P.none()), role("Helper", R["Helper"], 2, P.none()),
              role("Mod", R["Mod"], 3, MOD_PERMS), role("Yahoo", R["Yahoo"], 4, ALL),
              role("Admin", R["Admin"], 5, ALL)],
    "channels": [channel(GENERAL, "general", 0), channel(NEWS, "big-news", 1)],
    "members": [member(u) for u in ROLES_OF], "threads": [], "voice_states": [], "presences": [],
    "stage_instances": [], "guild_scheduled_events": [], "soundboard_sounds": [],
}


def message(mid, uid, content, cid=GENERAL, reply_to=None, pinned=False):
    data = {"id": str(mid), "channel_id": str(cid), "guild_id": str(GUILD), "author": user(uid, NAMES[uid]),
            "member": {k: v for k, v in member(uid).items() if k != "user"} if uid in ROLES_OF else None,
            "content": content, "timestamp": discord.utils.snowflake_time(mid).isoformat(), "edited_timestamp": None,
            "tts": False, "mention_everyone": False, "mentions": [], "mention_roles": [], "attachments": [],
            "embeds": [], "pinned": pinned, "type": 19 if reply_to else 0, "flags": 0}
    if data["member"] is None:
        del data["member"]
    for m in discord.utils.re.findall(r"<@(\d+)>", content):
        data["mentions"].append({**user(int(m), NAMES[int(m)]), "member": member(int(m))})
    if reply_to:
        data["message_reference"] = {"message_id": reply_to["id"], "channel_id": str(cid), "guild_id": str(GUILD)}
        data["referenced_message"] = reply_to
    return data


def said_in(body):
    """What a person would read in a message, whether it's a card or not."""
    return body.get("content") or "\n".join(p["content"] for p in parts_of(body.get("components") or []) if p["type"] == 10)


def parts_of(components):
    """Every part of a card, also the ones inside others."""
    for part in components:
        yield part
        yield from parts_of(part.get("components", []))


class ScriptedBrain(Brain):
    """Plays back AI turns: a list of tool calls, or a string to say."""

    def __init__(self):
        super().__init__([config.Provider("Fake", "k", "m", "http://x")])
        self.script, self.seen = [], []

    async def start(self): ...

    def open_chat(self, provider, system, messages, tools):
        brain = self
        brain.seen.append({"system": system, "messages": messages, "tools": [t["name"] for t in tools], "results": []})

        class Chat:
            async def step(self):
                turn = brain.script.pop(0)
                if isinstance(turn, str):
                    return Step(turn)
                return Step("", [Call(str(i), n, a) for i, (n, a) in enumerate(turn)])

            def add_results(self, results):
                brain.seen[-1]["results"] += [out for _, out in results]
        return Chat()


class World:
    def __init__(self, tmp_path):
        self.requests, self.past, self.answer, self.asked, self.told = [], [], True, [], []
        self.fail = {}
        self.stored, self.entrants = {}, []      # messages by ID, and who reacted with 🎉
        self.shown = {}                          # display names of banned people
        self.asleep, self.banned = {}, {OUTSIDER: "gone"}     # archived threads by ID, and names of banned people
        self.brain = ScriptedBrain()
        self.store = Storage(tmp_path / "t.db")
        self.bot = Yahoo(self.store, self.brain)
        self.bot.loop = self.bot.http.loop = asyncio.get_running_loop()
        conn = self.bot._connection
        conn.loop = self.bot.loop
        conn.user = discord.ClientUser(state=conn, data=user(BOT, "Yahoo"))
        self.guild = conn._add_guild_from_data(GUILD_DATA())
        self.bot.http.request = self.request

    async def request(self, route, *, files=None, form=None, reason=None, **kw):
        path = route.url.split("/v10", 1)[-1].split("?")[0]
        body = kw.get("json")
        if form:
            for part in form:
                if part["name"] == "payload_json":
                    body = json.loads(part["value"])
        if not path.endswith("/typing"):
            self.requests.append((route.method, path, kw.get("params") if route.method == "PUT" and not body else body, reason))
        for bit, exc in self.fail.items():
            if bit in f"{route.method} {path}" and route.method != "GET":
                raise exc
        if route.method == "PUT" and "/permissions/" in path:     # really apply it, so lock state sticks
            _, _, cid, _, target = path.split("/")
            ch = self.guild.get_channel(int(cid))
            kept = [o._asdict() for o in ch._overwrites if str(o.id) != target]
            ch._fill_overwrites({"permission_overwrites": [*kept, {**body, "id": target}]})
        if route.method == "DELETE" and "/permissions/" in path:
            _, _, cid, _, target = path.split("/")
            ch = self.guild.get_channel(int(cid))
            ch._fill_overwrites({"permission_overwrites": [o._asdict() for o in ch._overwrites if str(o.id) != target]})
        if path.startswith("/channels/") and path.count("/") == 2 and route.method in ("GET", "PATCH"):
            sleeping = self.asleep.get(int(path.rsplit("/", 1)[1]))
            if sleeping:
                return sleeping
            if route.method == "GET":
                raise http_error(404, 10003, "Unknown Channel")
        if route.method == "GET" and path.endswith("/messages"):
            before = int(kw.get("params", {}).get("before", 2**63))
            newest = sorted(self.past, key=lambda m: -int(m["id"]))
            return [m for m in newest if int(m["id"]) < before][:kw["params"]["limit"]]
        if route.method == "GET" and "/reactions/" in path:
            return [user(u, NAMES[u]) for u in self.entrants] if "after" not in kw.get("params", {}) else []
        if route.method == "GET" and "/messages/" in path:
            found = self.stored.get(path.rsplit("/", 1)[1])
            if not found:
                raise discord.NotFound(type("Resp", (), {"status": 404, "reason": "Not Found"})(), "gone")
            return found
        if route.method == "PUT" and "/bans/" in path:
            uid = int(path.rsplit("/", 1)[1])
            self.banned[uid] = NAMES.get(uid, "gone")
        if route.method == "DELETE" and "/bans/" in path:
            self.banned.pop(int(path.rsplit("/", 1)[1]), None)
        if "/bans" in path and route.method == "GET":
            banned = [{"user": {**user(uid, name), "global_name": self.shown.get(uid)}, "reason": None}
                      for uid, name in self.banned.items()]
            if not path.endswith("/bans"):
                one = [b for b in banned if b["user"]["id"] == path.rsplit("/", 1)[1]]
                if not one:
                    raise http_error(404, 10026, "Unknown Ban")
                return one[0]
            return banned if "after" not in kw.get("params", {}) else []
        if route.method == "GET" and "/members/" in path:       # everyone else is already cached
            gone = type("Resp", (), {"status": 404, "reason": "Not Found"})()
            raise discord.NotFound(gone, {"code": 10007, "message": "Unknown Member"})
        if route.method == "GET" and path.startswith("/users/"):
            return user(OUTSIDER, "gone")
        if path == "/users/@me/channels":
            return {"id": "900000000000000000", "type": 1, "recipients": [user(int(body["recipient_id"]), "x")]}
        if route.method == "PATCH" and "/messages/" in path and (card := self.stored.get(path.rsplit("/", 1)[1])) \
                and "content" in card and body and "components" in body:
            return json.loads(json.dumps(self.keep(card, {"flags": card.get("flags"), **body})))
        if route.method in ("POST", "PATCH") and "/messages" in path and "bulk" not in path:
            return self.keep(message(now_id(bump=len(self.stored)), BOT, (body or {}).get("content") or "",
                                     cid=int(path.split("/")[2])), body or {})
        if route.method == "PATCH" and "/members/" in path:
            return member(int(path.rsplit("/", 1)[1]))
        if route.method == "POST" and path.endswith("/roles"):
            return role(body["name"], now_id(), 1, P.none())
        if route.method == "POST" and path.endswith("/channels"):
            return {**channel(now_id(), body["name"], 5), "type": body["type"], "guild_id": str(GUILD),
                    "bitrate": 64000, "user_limit": 0}
        if route.method == "PATCH" and "/channels/" in path:
            return {**channel(GENERAL, "general", 0), **body, "guild_id": str(GUILD)}
        if route.method == "PATCH" and path.endswith("/roles"):
            return []
        if route.method == "PATCH" and "/roles/" in path:
            return role("x", int(path.rsplit("/", 1)[1]), 1, P.none())
        if route.method == "POST" and path.endswith("/threads"):
            made = thread(now_id(bump=len(self.asleep)), body["name"], body["type"])
            self.asleep[int(made["id"])] = made
            self.guild._add_thread(discord.Thread(guild=self.guild, state=self.bot._connection, data=made))
            return made
        if path.endswith("/incident-actions"):
            return body
        if route.method == "PATCH" and path == f"/guilds/{GUILD}":
            return GUILD_DATA()
        return None

    def add_channel(self, cid, name, kind=0, parent=None, rules=()):
        """kind 2 is voice, 4 a category, 15 a forum."""
        self.bot._connection.parse_channel_create({
            **channel(cid, name, 9), "type": kind, "guild_id": str(GUILD), "bitrate": 64000, "user_limit": 0,
            "parent_id": str(parent) if parent else None, "permission_overwrites": list(rules), "available_tags": []})
        return self.guild.get_channel(cid)

    def add_role(self, rid, name, pos, perms=P.none()):
        new = discord.Role(guild=self.guild, state=self.bot._connection, data=role(name, rid, pos, perms))
        self.guild._roles[rid] = new
        return new

    def add_thread(self, tid, name, kind=11):
        new = discord.Thread(guild=self.guild, state=self.bot._connection, data=thread(tid, name, kind))
        self.guild._add_thread(new)
        return new

    async def hears(self, uid, content, reply_to=None, **extra):
        """Someone writes in #general."""
        await self.bot.on_message(discord.Message(
            state=self.bot._connection, channel=self.guild.get_channel(GENERAL),
            data={**message(now_id(bump=5), uid, content, reply_to=reply_to), **extra}))

    async def says(self, uid, content, *script, reply_to=None, **extra):
        """Someone writes in #general while the AI follows `script`. Returns Yahoo's answer."""
        self.requests.clear()
        self.brain.script[:] = script
        await self.hears(uid, content, reply_to, **extra)
        sent = [said_in(b) for m, p, b, _ in self.requests if m == "POST" and p == f"/channels/{GENERAL}/messages"]
        return sent[-1] if sent else None

    def did(self, method, bit):
        return [r for r in self.requests if r[0] == method and bit in r[1]]

    # Cards with buttons and menus
    def keep(self, made, body):
        """Saves a message of Yahoo's. Like Discord, gives every part of a card an ID."""
        made.update(embeds=body.get("embeds") or [], components=body.get("components") or [],
                    flags=body.get("flags") or 0)
        parts = list(parts_of(made["components"]))
        taken = {p.get("id") for p in parts}
        free = (n for n in range(1, 99) if n not in taken)
        for part in parts:
            part.setdefault("id", next(free))
        self.stored[made["id"]] = made
        return made

    def cards(self, cid=GENERAL):
        """The cards in a channel as they are now, oldest first."""
        return [m for m in self.stored.values() if m["components"] and m["channel_id"] == str(cid)]

    def text_of(self, card):
        return "\n".join(p["content"] for p in parts_of(card["components"]) if p["type"] == 10)

    def buttons_of(self, card):
        """The buttons that can be pressed."""
        return [p["label"] for p in parts_of(card["components"])
                if p["type"] == 2 and "custom_id" in p and not p.get("disabled")]

    async def press(self, uid, card, start, *picked):
        """Someone presses a button, or picks things in a menu. Its ID begins with `start`.
        Returns what Yahoo tells only them."""
        self.requests.clear()
        self.told.clear()
        part = next(p for p in parts_of(card["components"]) if p.get("custom_id", "").startswith(start))
        where, who = self.guild.get_channel_or_thread(int(card["channel_id"])), self.guild.get_member(uid)
        data = {"custom_id": part["custom_id"], "component_type": part["type"]}
        if part["type"] != 2:
            data["values"] = [str(p) for p in picked]
        if part["type"] == 6:
            data["resolved"] = {"roles": {str(r): role("x", r, 1, P.none()) for r in picked}}
        if part["type"] == 8:
            data["resolved"] = {"channels": {str(c): {**channel(c, "x", 1), "permissions": "0"} for c in picked}}
        self.bot._connection.parse_interaction_create({
            "id": str(now_id()), "application_id": str(BOT), "type": 3, "token": card["id"], "version": 1,
            "guild_id": str(GUILD), "channel": channel(where.id, where.name, 0), "message": json.loads(json.dumps(card)),
            "member": {**member(uid), "permissions": str(where.permissions_for(who).value)},
            "app_permissions": str(where.permissions_for(self.guild.me).value),
            "attachment_size_limit": 10**7, "data": data})
        while running := list(self.bot._connection._view_store._ViewStore__tasks):
            await asyncio.gather(*running)
        return "\n".join(self.told)

    async def answer_press(self, route, *, payload=None, multipart=None, **_):
        path = route.url.split("/v10", 1)[-1].split("?")[0]
        if multipart:
            payload = json.loads(next(p["value"] for p in multipart if p["name"] == "payload_json"))
        if path.startswith("/interactions/"):
            self.told += [said_in(payload["data"])] if payload["type"] == 4 else []
            if payload["type"] == 7:        # the card itself changes
                self.keep(self.stored[path.split("/")[3]], {"flags": 1 << 15, **payload["data"]})
            return {"interaction": {"id": "1", "type": 3}}
        if route.method == "POST":
            assert payload["flags"] & 64, "everyone can see it"
            self.told.append(said_in(payload))
            return message(now_id(), BOT, said_in(payload))
        card = self.stored[path.split("/")[3]]      # the token of the press is the ID of the card
        if route.method == "PATCH":
            self.keep(card, {"flags": card["flags"], **payload})
        return json.loads(json.dumps(card))

    @property
    def results(self):
        return self.brain.seen[-1]["results"]


@pytest.fixture
async def world(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OWNER_ID", OWNER)
    w = World(tmp_path)

    class AutoView(toolkit.ConfirmView):
        def __init__(self, user_id, question):
            super().__init__(user_id, question)
            w.asked.append(user_id)
            if w.answer is not None:
                self.pressed = True
                self.settle(w.answer)

    async def answer_press(_adapter, *args, **kw):
        return await w.answer_press(*args, **kw)

    monkeypatch.setattr(AsyncWebhookAdapter, "request", answer_press)
    monkeypatch.setattr(toolkit, "ConfirmView", AutoView)
    monkeypatch.setattr(config, "CONFIRM_SECONDS", 0.05)
    yield w
    w.store.close()
    await asyncio.sleep(0)


@pytest.fixture
def own_emojis(monkeypatch):
    """As if Yahoo's emojis were uploaded already."""
    ids = {name: 15 * 10**17 + n for n, name in enumerate(emojis.SWAP.values())}
    monkeypatch.setattr(emojis, "IDS", ids)
    return ids
