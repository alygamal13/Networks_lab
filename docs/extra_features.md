# Additional Features (Habiba: H1, H2, H3, H5, H6)

> Draft for the design PDF. Replace every `TODO` with real numbers from our tests.
> Code: `server/db.py` (database), `server/accounts.py` (HTTP endpoints).

## Feature 1 — User registration + persistent message history
- **Storage:** SQLite, one file `chat.db` (no install, works offline on the local Wi-Fi).
  Tables: `users`, `messages`, `groups`, `group_members`. Built by `server/create_tables.py`
  (the `.db` file itself is git-ignored).
- **Registration / login:** `POST /register`, `POST /login`.
  - Passwords are never stored: salted PBKDF2-SHA256 (100,000 rounds) is saved as `salt$hash`.
  - Comparison uses `hmac.compare_digest` (constant time).
- **Every message is saved** before it is delivered (`db.save_message`, step 2 of the server flow).
- **Full history:** `GET /history/{user}?with=<other>` or `?group=<id>` returns the whole chat,
  so a new phone logging in sees everything (history across devices).
- **Offline sync:** `db.get_missed(user, after_msgId)` returns what the user missed
  (private + their groups), ordered by save order, via `GET /missed/{user}?after=<msgId>`.
- **No loss / no duplicates:** `msg_id` is the PRIMARY KEY. A resend is ignored by
  `INSERT OR IGNORE`; `save_message` returns `False`, so it is not delivered twice but is still acked.
- **Safety:** all queries use `?` placeholders (no SQL injection; covered by a unit test).

## Feature 2 — Group chat
- Message format: `groupId` set, `to` = `null` (exactly one of the two, checked by `protocol.py`).
- Database: `groups` + `group_members` tables; `db.get_group_members(groupId)` gives the
  recipients for the server's fan-out (Aly, `main.py`); `db.get_missed` also returns group messages.
- Endpoints: `POST /groups`, `GET /groups/{user}`.

## Performance comparison for an extra feature (H5)
- TODO: group delivery latency, 2 vs 4 members; and/or history loaded from DB vs memory.
- TODO: results table + one sentence explaining why.

## Known limits (be honest in the defense)
- Username in the URL is not yet proven by a token, so history/login are LAN-demo level security.
- SQLite calls are blocking; fine for 4 users, a larger system would use a thread pool or async driver.
