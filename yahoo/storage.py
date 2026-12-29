"""SQLite storage: chat memory, server settings, warnings and the action log."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import config


class Storage:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY, convo TEXT, user_id INTEGER, role TEXT, content TEXT);
            CREATE INDEX IF NOT EXISTS history_convo ON history (convo, id);
            CREATE TABLE IF NOT EXISTS settings (
                guild_id INTEGER, key TEXT, value TEXT, PRIMARY KEY (guild_id, key));
            CREATE TABLE IF NOT EXISTS warnings (
                id INTEGER PRIMARY KEY, guild_id INTEGER, user_id INTEGER, by_id INTEGER,
                reason TEXT, at INTEGER);
            CREATE TABLE IF NOT EXISTS actions (
                id INTEGER PRIMARY KEY, guild_id INTEGER, by_id INTEGER, tool TEXT,
                summary TEXT, at INTEGER);
            CREATE TABLE IF NOT EXISTS timers (
                id INTEGER PRIMARY KEY, guild_id INTEGER, key TEXT, tool TEXT, args TEXT, due INTEGER);
            CREATE TABLE IF NOT EXISTS entries (
                message_id INTEGER, user_id INTEGER, PRIMARY KEY (message_id, user_id));
        """)
        # Columns added after the first release
        for table, column in (("actions", "batch INTEGER"), ("actions", "undo TEXT"),
                              ("actions", "undone INTEGER DEFAULT 0"), ("timers", "tries INTEGER DEFAULT 0")):
            have = {row["name"] for row in self.db.execute(f"PRAGMA table_info({table})")}
            if column.split()[0] not in have:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")

    def close(self):
        self.db.close()

    def backup(self, folder: Path, keep: int) -> Path | None:
        """One copy per day, made safely while the bot runs. Returns it if it was made just now."""
        target = folder / f"yahoo-{time.strftime('%Y-%m-%d')}.db"
        if target.exists():
            return None
        with self.db:       # cleared warnings can be brought back for a day or two, then they're really gone
            self.db.execute("UPDATE actions SET undo = NULL WHERE tool = 'clear_warnings' AND at < ?",
                            (int(time.time()) - 86400,))
        self.drop_old_entries()
        folder.mkdir(exist_ok=True)
        part = target.with_suffix(".part")
        part.unlink(missing_ok=True)
        with closing(sqlite3.connect(part)) as copy:
            self.db.backup(copy)
        part.replace(target)
        for old in sorted(folder.glob("yahoo-????-??-??.db"))[:-keep]:
            old.unlink()
        return target

    # Chat memory. user_id is the person being talked to, on both sides of the exchange.
    def remember(self, convo: str, user_id: int, said: str, reply: str, keep: int = 200):
        with self.db:
            self.db.executemany(
                "INSERT INTO history (convo, user_id, role, content) VALUES (?, ?, ?, ?)",
                [(convo, user_id, "user", said), (convo, user_id, "assistant", reply)])
            self.db.execute(
                "DELETE FROM history WHERE convo = ? AND id NOT IN "
                "(SELECT id FROM history WHERE convo = ? ORDER BY id DESC LIMIT ?)", (convo, convo, keep))

    def recall(self, convo: str, limit: int, user_id: int | None = None) -> list[dict]:
        rows = self.db.execute(
            "SELECT role, content FROM history WHERE convo = ? AND (? IS NULL OR user_id = ?) "
            "ORDER BY id DESC LIMIT ?", (convo, user_id, user_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def forget(self, convo: str):
        with self.db:
            self.db.execute("DELETE FROM history WHERE convo = ?", (convo,))

    # Per-server settings
    def get(self, guild_id: int, key: str, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE guild_id = ? AND key = ?",
                              (guild_id, key)).fetchone()
        return json.loads(row["value"]) if row else default

    def set(self, guild_id: int, key: str, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?, ?)",
                            (guild_id, key, json.dumps(value)))

    # Warnings
    def warn(self, guild_id: int, user_id: int, by_id: int, reason: str) -> int:
        with self.db:
            self.db.execute("INSERT INTO warnings (guild_id, user_id, by_id, reason, at) VALUES (?, ?, ?, ?, ?)",
                            (guild_id, user_id, by_id, reason, int(time.time())))
        return len(self.warnings(guild_id, user_id))

    def warnings(self, guild_id: int, user_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM warnings WHERE guild_id = ? AND user_id = ? ORDER BY id", (guild_id, user_id))]

    def clear_warnings(self, guild_id: int, user_id: int) -> int:
        with self.db:
            return self.db.execute("DELETE FROM warnings WHERE guild_id = ? AND user_id = ?",
                                   (guild_id, user_id)).rowcount

    def give_back_warnings(self, rows: list[dict]):
        with self.db:
            self.db.executemany("INSERT INTO warnings (guild_id, user_id, by_id, reason, at) "
                                "VALUES (:guild_id, :user_id, :by_id, :reason, :at)", rows)

    # Action log. `batch` is the command message, `undo` the tool call or calls that reverse the action.
    def log_action(self, guild_id: int, by_id: int, tool: str, summary: str, batch: int = 0,
                   undo=None, undone: bool = False):
        with self.db:
            self.db.execute(
                "INSERT INTO actions (guild_id, by_id, tool, summary, at, batch, undo, undone) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, by_id, tool, summary, int(time.time()), batch,
                 json.dumps(undo) if undo else None, undone))

    def recent_actions(self, guild_id: int, limit: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM actions WHERE guild_id = ? ORDER BY id DESC LIMIT ?", (guild_id, limit))]

    def last_batch(self, guild_id: int, by_id: int) -> list[dict]:
        """Everything the person's latest command did, newest first."""
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM actions WHERE guild_id = ? AND by_id = ? AND undone = 0 AND batch = ("
            "SELECT batch FROM actions WHERE guild_id = ? AND by_id = ? AND undone = 0 ORDER BY id DESC LIMIT 1) "
            "ORDER BY id DESC", (guild_id, by_id, guild_id, by_id))]

    def mark_undone(self, action_id: int):
        with self.db:
            self.db.execute("UPDATE actions SET undone = 1 WHERE id = ?", (action_id,))

    # Timers: a tool call to run later. One per key, so a newer decision replaces an older one.
    def set_timer(self, guild_id: int, key: str, minutes: int | None, tool: str = "", args: dict | None = None,
                  due: int | None = None):
        with self.db:
            self.db.execute("DELETE FROM timers WHERE guild_id = ? AND key = ?", (guild_id, key))
            if minutes or due:
                self.db.execute("INSERT INTO timers (guild_id, key, tool, args, due) VALUES (?, ?, ?, ?, ?)",
                                (guild_id, key, tool, json.dumps(args), due or int(time.time()) + minutes * 60))

    def timer(self, guild_id: int, key: str) -> dict | None:
        row = self.db.execute("SELECT * FROM timers WHERE guild_id = ? AND key = ?", (guild_id, key)).fetchone()
        return {**dict(row), "args": json.loads(row["args"])} if row else None

    def due_timers(self) -> list[dict]:
        return [{**dict(r), "args": json.loads(r["args"])} for r in self.db.execute(
            "SELECT * FROM timers WHERE due <= ? ORDER BY due", (int(time.time()),))]

    def scheduled(self, guild_id: int) -> list[dict]:
        """Reminders and giveaways, which people see by number."""
        return [{**dict(r), "args": json.loads(r["args"]), "number": int(r["key"].split(":")[1])}
                for r in self.db.execute("SELECT * FROM timers WHERE guild_id = ? AND key LIKE 'later:%' "
                                         "ORDER BY due", (guild_id,))]

    # Who joined which giveaway, by the message of its card
    def enter(self, message_id: int, user_id: int) -> bool:
        """Joins, or leaves again. True if they're in now."""
        with self.db:
            if self.db.execute("DELETE FROM entries WHERE message_id = ? AND user_id = ?", (message_id, user_id)).rowcount:
                return False
            self.db.execute("INSERT INTO entries VALUES (?, ?)", (message_id, user_id))
        return True

    def entered(self, message_id: int) -> list[int]:
        return [r["user_id"] for r in self.db.execute(
            "SELECT user_id FROM entries WHERE message_id = ? ORDER BY rowid", (message_id,))]

    def drop_entries(self, message_id: int):
        with self.db:
            self.db.execute("DELETE FROM entries WHERE message_id = ?", (message_id,))

    def drop_old_entries(self):
        """Card IDs hold the time they were posted. Giveaways that are still running keep theirs."""
        running = {json.loads(r["args"]).get("message") for r in self.db.execute(
            "SELECT args FROM timers WHERE tool = 'finish_giveaway'")}
        oldest = (int((time.time() - config.ENTRIES_KEPT_DAYS * 86400) * 1000) - 1420070400000) << 22
        for row in self.db.execute("SELECT DISTINCT message_id FROM entries WHERE message_id < ?", (oldest,)).fetchall():
            if str(row["message_id"]) not in running:
                self.drop_entries(row["message_id"])

    def erase(self, user_id: int) -> dict[str, int]:
        """What a person can have deleted themself. Returns how much there was of each."""
        own = [r["id"] for r in self.db.execute("SELECT id, args FROM timers WHERE tool = 'post_scheduled'")
               if (a := json.loads(r["args"]))["by"] == str(user_id) == a["who"]]
        with self.db:
            self.db.executemany("DELETE FROM timers WHERE id = ?", [(i,) for i in own])
            return {"chats": self.db.execute("DELETE FROM history WHERE user_id = ?", (user_id,)).rowcount,
                    "reminders": len(own),
                    "entries": self.db.execute("DELETE FROM entries WHERE user_id = ?", (user_id,)).rowcount}

    # `due` is compared too: SQLite can give a new timer the ID of a deleted one.
    def postpone(self, timer: dict) -> bool:
        """Done right before running one, so it comes back if it fails or the bot stops halfway.
        Waits longer each time, up to an hour. False if it was cancelled in the meantime."""
        due = int(time.time()) + min(60 * 2 ** timer["tries"], 3600)
        with self.db:
            found = self.db.execute("UPDATE timers SET due = ?, tries = tries + 1 WHERE id = ? AND due = ?",
                                    (due, timer["id"], timer["due"])).rowcount
        timer.update(due=due, tries=timer["tries"] + 1)
        return bool(found)

    def drop_timer(self, timer: dict):
        with self.db:
            self.db.execute("DELETE FROM timers WHERE id = ? AND due = ?", (timer["id"], timer["due"]))
