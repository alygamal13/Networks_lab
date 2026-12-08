"""
db.py - SQLite database for the chat server.
Owner: Habiba (tasks H1, H2, H3).

Where this is described in the project spec / plan:
  - H1  "SQLite database: users, messages and groups tables; save every message"
  - H2  "Get missed messages query: everything after a given msgId"
        -> spec checklist: "Instant synchronization of messages when clients
           reconnect from offline mode"
  - H3  "User registration/login backend and full chat history"
        -> spec "Additional functionalities": user registration + persistent
           database storage, retrieval of full message history
  - "No message duplication" (spec checklist) -> msg_id is the PRIMARY KEY.

The functions other members call (see docs/decisions.md section 3):
    save_message(msg)            -> True if new, False if duplicate
    get_missed(username, after)  -> list of messages, oldest first
    get_group_members(group_id)  -> list of usernames

Message format (docs/protocols.md):
    { msgId, type, from, to, groupId, timestamp, body }
"""

import hashlib
import hmac
import os
import sqlite3
from typing import Dict, List, Optional

# The whole database is ONE file next to this script. It is in .gitignore:
# everyone builds their own copy with create_tables.py.
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat.db")

# "IF NOT EXISTS" -> running this twice is harmless.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL          -- "salt$hash"; NEVER the real password
);

CREATE TABLE IF NOT EXISTS messages (
    msg_id    TEXT PRIMARY KEY,          -- PRIMARY KEY => DB itself rejects duplicates
    type      TEXT NOT NULL,
    sender    TEXT NOT NULL,
    recipient TEXT,                      -- NULL for group messages
    group_id  TEXT,                      -- NULL for private messages
    timestamp INTEGER NOT NULL,          -- milliseconds since 1970 (same as the protocol)
    body      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    group_id TEXT PRIMARY KEY,
    name     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id TEXT NOT NULL,
    username TEXT NOT NULL,
    PRIMARY KEY (group_id, username)
);
"""


def get_connection() -> sqlite3.Connection:
    """Open a connection. We open one per call: simple and safe, because
    a SQLite connection must not be shared between threads."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["body"]
    return conn


def init_db() -> None:
    """Create the 4 tables if they do not exist yet (called when the server starts)."""
    conn = get_connection()
    try:
        with conn:  # "with conn" = commit if OK, rollback if error
            conn.executescript(SCHEMA)
    finally:
        conn.close()


# ===========================================================================
# H3 - Users: registration + login
# ===========================================================================

def _hash_password(password: str, salt: Optional[str] = None) -> str:
    """Return 'salt$hash'.

    - salt  = random text, so two users with the same password get different hashes
    - PBKDF2 repeated 100,000 times = slow on purpose, so guessing passwords is hard
    """
    salt = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 salt.encode("utf-8"), 100_000)
    return f"{salt}${digest.hex()}"


def register_user(username: str, password: str) -> bool:
    """Create an account. Returns False if the username is already taken."""
    conn = get_connection()
    try:
        with conn:
            conn.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)",
                         (username, _hash_password(password)))
        return True
    except sqlite3.IntegrityError:  # PRIMARY KEY clash = name taken
        return False
    finally:
        conn.close()


def verify_login(username: str, password: str) -> bool:
    """True only if the user exists AND the password matches."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE username = ?",
                           (username,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return False
    stored = row["password_hash"]
    salt = stored.split("$")[0]
    # compare_digest takes the same time however many characters match,
    # so an attacker can't learn the hash by timing us.
    return hmac.compare_digest(stored, _hash_password(password, salt))


def list_users() -> List[str]:
    """All registered usernames (the client's contact list)."""
    conn = get_connection()
    try:
        return [r["username"] for r in
                conn.execute("SELECT username FROM users ORDER BY username")]
    finally:
        conn.close()


# ===========================================================================
# H1 - Save every message (duplicates rejected by the PRIMARY KEY)
# ===========================================================================

def save_message(msg: Dict) -> bool:
    """Save one chat message.

    Returns True  -> it is NEW (caller should deliver it).
    Returns False -> that msgId already exists = a resend (caller must NOT
                     deliver it again, but still acks it). See
                     docs/decisions.md section 4, step 2.
    """
    conn = get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO messages "
                "(msg_id, type, sender, recipient, group_id, timestamp, body) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (msg["msgId"], msg["type"], msg["from"], msg["to"],
                 msg["groupId"], msg["timestamp"], msg["body"]))
            # OR IGNORE: if msg_id exists nothing is inserted and rowcount is 0.
            return cur.rowcount == 1
    finally:
        conn.close()


def _row_to_msg(row: sqlite3.Row) -> Dict:
    """Turn a DB row back into the shared 7-field message format."""
    return {"msgId": row["msg_id"], "type": row["type"], "from": row["sender"],
            "to": row["recipient"], "groupId": row["group_id"],
            "timestamp": row["timestamp"], "body": row["body"]}


# ===========================================================================
# H2 - Missed messages (offline sync)
# ===========================================================================

def get_missed(username: str, after_msg_id: Optional[str] = None) -> List[Dict]:
    """Messages for `username` saved AFTER message `after_msg_id`, oldest first.

    Includes private messages sent TO them, private messages sent BY them
    (so a second device sees its own side of every chat too) and messages of
    groups they are in (their own group messages included).
    after_msg_id=None (or an id we don't know) -> everything.

    "After" means the ORDER THEY WERE SAVED (SQLite's hidden rowid counter),
    not the timestamp: phone clocks can be wrong, the server's save order can't.
    """
    conn = get_connection()
    try:
        last_rowid = 0
        if after_msg_id:
            row = conn.execute("SELECT rowid FROM messages WHERE msg_id = ?",
                               (after_msg_id,)).fetchone()
            if row:
                last_rowid = row["rowid"]
        rows = conn.execute(
            "SELECT * FROM messages "
            "WHERE rowid > ? "
            "  AND (recipient = ? OR sender = ? OR group_id IN "
            "       (SELECT group_id FROM group_members WHERE username = ?)) "
            "ORDER BY rowid",
            (last_rowid, username, username, username)).fetchall()
    finally:
        conn.close()
    return [_row_to_msg(r) for r in rows]


# ===========================================================================
# H3 - Full chat history
# ===========================================================================

def get_history(username: str, other: Optional[str] = None,
                group_id: Optional[str] = None) -> List[Dict]:
    """The whole conversation, oldest first: private (username <-> other)
    or a whole group chat. Both directions are included, so a NEW phone
    logging in sees everything (history across devices)."""
    conn = get_connection()
    try:
        if group_id:
            rows = conn.execute("SELECT * FROM messages WHERE group_id = ? "
                                "ORDER BY rowid", (group_id,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM messages WHERE group_id IS NULL AND "
                "((sender = ? AND recipient = ?) OR (sender = ? AND recipient = ?)) "
                "ORDER BY rowid", (username, other, other, username)).fetchall()
    finally:
        conn.close()
    return [_row_to_msg(r) for r in rows]


# ===========================================================================
# Groups (extra feature 2: group chat - database side)
# ===========================================================================

def create_group(group_id: str, name: str, members: List[str]) -> None:
    """Create a group and add its members (adding someone twice is ignored)."""
    conn = get_connection()
    try:
        with conn:
            conn.execute("INSERT OR IGNORE INTO groups (group_id, name) VALUES (?, ?)",
                         (group_id, name))
            conn.executemany("INSERT OR IGNORE INTO group_members VALUES (?, ?)",
                             [(group_id, m) for m in members])
    finally:
        conn.close()


def get_group_members(group_id: str) -> List[str]:
    """Usernames in the group. Aly's server calls this to send a group message
    to every member."""
    conn = get_connection()
    try:
        return [r["username"] for r in conn.execute(
            "SELECT username FROM group_members WHERE group_id = ?", (group_id,))]
    finally:
        conn.close()


def get_user_groups(username: str) -> List[Dict]:
    """Groups this user belongs to (for the client's group list)."""
    conn = get_connection()
    try:
        return [{"groupId": r["group_id"], "name": r["name"]} for r in conn.execute(
            "SELECT g.group_id, g.name FROM groups g "
            "JOIN group_members m ON m.group_id = g.group_id "
            "WHERE m.username = ? ORDER BY g.name", (username,))]
    finally:
        conn.close()
