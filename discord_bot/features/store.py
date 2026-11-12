"""The bot's own data (warnings, later XP, tickets, giveaways) in bot_data.db, a SQLite file next to bot.py.

@note Discord-only data stays out of the game's MariaDB: the bot's MariaDB account keeps read-only access to game data.
Back it up by copying bot_data.db while the bot is stopped.
"""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "bot_data.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS warns (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    mod_id   INTEGER NOT NULL,
    reason   TEXT    NOT NULL,
    at       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS warns_user ON warns (guild_id, user_id);
CREATE TABLE IF NOT EXISTS levels (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    xp       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS levels_top ON levels (guild_id, xp);
CREATE TABLE IF NOT EXISTS tickets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    channel_id INTEGER NOT NULL DEFAULT 0,
    opened_at  INTEGER NOT NULL,
    closed_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tickets_open ON tickets (guild_id, user_id, closed_at);
CREATE TABLE IF NOT EXISTS giveaways (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL DEFAULT 0,
    host_id    INTEGER NOT NULL,
    prize      TEXT    NOT NULL,
    winners    INTEGER NOT NULL,
    ends_at    INTEGER NOT NULL,
    ended      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS giveaway_entries (
    giveaway_id INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    PRIMARY KEY (giveaway_id, user_id)
);
"""


@contextmanager
def connect():
    """one short connection: commits on success, rolls back on error, always closed"""
    conn = sqlite3.connect(PATH, timeout=10)
    try:
        with conn:
            conn.executescript(SCHEMA)
            yield conn
    finally:
        conn.close()


def add_warn(guild_id: int, user_id: int, mod_id: int, reason: str) -> int:
    """stores it, returns how many warnings they have now"""
    with connect() as conn:
        conn.execute("INSERT INTO warns (guild_id, user_id, mod_id, reason, at) VALUES (?, ?, ?, ?, ?)",
                     (guild_id, user_id, mod_id, reason, int(time.time())))
        return conn.execute("SELECT COUNT(*) FROM warns WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()[0]


def warnings(guild_id: int, user_id: int) -> list[tuple[int, int, str, int]]:
    """(id, mod_id, reason, at), newest first"""
    with connect() as conn:
        return conn.execute("SELECT id, mod_id, reason, at FROM warns WHERE guild_id = ? AND user_id = ? ORDER BY id DESC",
                            (guild_id, user_id)).fetchall()


def clear_warns(guild_id: int, user_id: int) -> int:
    """removes all their warnings, returns how many there were"""
    with connect() as conn:
        return conn.execute("DELETE FROM warns WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).rowcount


def add_xp(guild_id: int, user_id: int, amount: int) -> tuple[int, int]:
    """adds (or with a negative amount takes, never below 0) XP, returns (xp before, xp after)"""
    with connect() as conn:
        row = conn.execute("SELECT xp FROM levels WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        before = row[0] if row else 0
        after = max(0, before + amount)
        conn.execute("INSERT INTO levels (guild_id, user_id, xp) VALUES (?, ?, ?) "
                     "ON CONFLICT (guild_id, user_id) DO UPDATE SET xp = excluded.xp", (guild_id, user_id, after))
        return before, after


def xp_of(guild_id: int, user_id: int) -> tuple[int, int]:
    """(their xp, their place on the server's board; 0 = no xp yet)"""
    with connect() as conn:
        row = conn.execute("SELECT xp FROM levels WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        if not row or row[0] <= 0:
            return 0, 0
        place = conn.execute("SELECT COUNT(*) + 1 FROM levels WHERE guild_id = ? AND xp > ?", (guild_id, row[0])).fetchone()[0]
        return row[0], place


def top_xp(guild_id: int, limit: int = 10) -> list[tuple[int, int]]:
    """(user_id, xp), most first"""
    with connect() as conn:
        return conn.execute("SELECT user_id, xp FROM levels WHERE guild_id = ? AND xp > 0 ORDER BY xp DESC, user_id LIMIT ?",
                            (guild_id, limit)).fetchall()


def reset_xp(guild_id: int, user_id: int) -> int:
    """sets them back to 0, returns the xp they had"""
    with connect() as conn:
        row = conn.execute("SELECT xp FROM levels WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        conn.execute("DELETE FROM levels WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        return row[0] if row else 0


# ---------- tickets ----------

def open_ticket(guild_id: int, user_id: int) -> int | None:
    """a new ticket number, or None when they already have one open"""
    with connect() as conn:
        if conn.execute("SELECT 1 FROM tickets WHERE guild_id = ? AND user_id = ? AND closed_at = 0", (guild_id, user_id)).fetchone():
            return None
        return conn.execute("INSERT INTO tickets (guild_id, user_id, opened_at) VALUES (?, ?, ?)",
                            (guild_id, user_id, int(time.time()))).lastrowid


def set_ticket_channel(ticket_id: int, channel_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE tickets SET channel_id = ? WHERE id = ?", (channel_id, ticket_id))


def open_ticket_of(guild_id: int, user_id: int) -> tuple[int, int] | None:
    """(ticket number, channel id) of their open ticket"""
    with connect() as conn:
        return conn.execute("SELECT id, channel_id FROM tickets WHERE guild_id = ? AND user_id = ? AND closed_at = 0",
                            (guild_id, user_id)).fetchone()


def ticket_in(channel_id: int) -> tuple[int, int] | None:
    """(ticket number, owner id) of the open ticket in this channel"""
    with connect() as conn:
        return conn.execute("SELECT id, user_id FROM tickets WHERE channel_id = ? AND closed_at = 0", (channel_id,)).fetchone()


def close_ticket(ticket_id: int) -> bool:
    """True if this call closed it (False: someone else closed it first)"""
    with connect() as conn:
        return conn.execute("UPDATE tickets SET closed_at = ? WHERE id = ? AND closed_at = 0", (int(time.time()), ticket_id)).rowcount == 1


# ---------- giveaways ----------

def new_giveaway(guild_id: int, channel_id: int, host_id: int, prize: str, winners: int, ends_at: int) -> int:
    with connect() as conn:
        return conn.execute("INSERT INTO giveaways (guild_id, channel_id, host_id, prize, winners, ends_at) VALUES (?, ?, ?, ?, ?, ?)",
                            (guild_id, channel_id, host_id, prize, winners, ends_at)).lastrowid


def set_giveaway_message(giveaway_id: int, message_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE giveaways SET message_id = ? WHERE id = ?", (message_id, giveaway_id))


def giveaway(giveaway_id: int) -> tuple | None:
    """(id, guild_id, channel_id, message_id, host_id, prize, winners, ends_at, ended)"""
    with connect() as conn:
        return conn.execute("SELECT id, guild_id, channel_id, message_id, host_id, prize, winners, ends_at, ended FROM giveaways WHERE id = ?",
                            (giveaway_id,)).fetchone()


def due_giveaways(now: int) -> list[int]:
    with connect() as conn:
        return [r[0] for r in conn.execute("SELECT id FROM giveaways WHERE ended = 0 AND ends_at <= ?", (now,)).fetchall()]


def toggle_entry(giveaway_id: int, user_id: int) -> tuple[bool, int] | None:
    """(joined now?, entries) or None when it's over"""
    with connect() as conn:
        row = conn.execute("SELECT ended FROM giveaways WHERE id = ?", (giveaway_id,)).fetchone()
        if not row or row[0]:
            return None
        joined = conn.execute("INSERT OR IGNORE INTO giveaway_entries (giveaway_id, user_id) VALUES (?, ?)", (giveaway_id, user_id)).rowcount == 1
        if not joined:
            conn.execute("DELETE FROM giveaway_entries WHERE giveaway_id = ? AND user_id = ?", (giveaway_id, user_id))
        count = conn.execute("SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id = ?", (giveaway_id,)).fetchone()[0]
        return joined, count


def entries(giveaway_id: int) -> list[int]:
    with connect() as conn:
        return [r[0] for r in conn.execute("SELECT user_id FROM giveaway_entries WHERE giveaway_id = ?", (giveaway_id,)).fetchall()]


def end_giveaway(giveaway_id: int) -> bool:
    """True if this call ended it (the loop and /gend can't both draw)"""
    with connect() as conn:
        return conn.execute("UPDATE giveaways SET ended = 1 WHERE id = ? AND ended = 0", (giveaway_id,)).rowcount == 1
