# Additional Features (Habiba: H1, H2, H3, H4, H5, H6)

> Section for the design PDF.
> Code: `server/db.py` (database), `server/accounts.py` (HTTP endpoints),
> `server/metrics.py` (dashboard), `perf/bench_groups.py` (comparison).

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
- **Offline sync:** `db.get_missed(user, after_msgId)` returns what the user missed,
  ordered by save order, via `GET /missed/{user}?after=<msgId>`: private messages
  to **and from** the user, and every message of their groups. Including the
  user's own messages means a second phone or a reload shows both sides of every chat.
- **No loss / no duplicates:** `msg_id` is the PRIMARY KEY. A resend is ignored by
  `INSERT OR IGNORE`; `save_message` returns `False`, so it is not delivered twice but is still acked.
- **Safety:** all queries use `?` placeholders (no SQL injection; covered by a unit test).

## Feature 2 — Group chat
- Message format: `groupId` set, `to` = `null` (exactly one of the two, checked by `protocol.py`).
- Database: `groups` + `group_members` tables; `db.get_group_members(groupId)` gives the
  recipients for the server's fan-out (Aly, `main.py`); `db.get_missed` also returns group messages.
- Endpoints: `POST /groups`, `GET /groups/{user}`.

## Server metrics dashboard (H4)
- `server/metrics.py` keeps counters; `main.route_message` updates them for every
  chat message on **both** protocols.
- `GET /dashboard` = a page that refreshes every second; `GET /metrics` = the same numbers as JSON.
- Shows: active connections (WebSocket + SSE), messages/sec and bytes/sec in and out
  (average over the last 10 s), and totals: received, delivered, duplicates blocked, bytes in/out.
- Bytes = the JSON text of each message. Acks, HTTP headers and TCP/IP headers are not counted.

## Performance comparison for an extra feature (H5): group with 2 vs 4 members
- **Tool:** `perf/bench_groups.py`. Real server, temporary database, Protocol 1, loopback
  (no Wi-Fi). Member 0 sends 50 group messages, one at a time. Results:
  `perf/results_groups.md`, graph `perf/groups_latency.png`.

| Members | Copies per message | To one member (ms) | To all members (ms) | Ack (ms) | Bytes in / msg | Bytes out / msg |
|---|---|---|---|---|---|---|
| 2 | 1 | 1.87 | 1.87 | 1.92 | 167 | 167 |
| 4 | 3 | 2.13 | 2.21 | 2.24 | 167 | 500 |

- **Why:** the server checks and saves a group message **once**, then sends one copy per
  other member. So bytes out grow 3× (one copy each), but latency grows only about 18%
  (each extra member adds just one more send). The ack comes after the last delivery,
  so the sender's tick also appears slightly later in a bigger group.

## Known limits (be honest in the defense)
- Username in the URL is not yet proven by a token, so history/login are LAN-demo level security.
- SQLite calls are blocking; fine for 4 users, a larger system would use a thread pool or async driver.
