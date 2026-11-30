# Team decisions: how our parts connect

These are the rules every member codes against, so our parts fit together
without waiting for each other. They match the code already on `main`
(Aly's `server/main.py` and `server/connection_manager.py`).
If you need to change one, tell the team first, then update this file.

## 1. Message format
Every message has these **7 fields**, always all present (unused ones are `null`):
`{ msgId, type, from, to, groupId, timestamp, body }`. Details and examples are in `docs/protocols.md`.

| Decision | Value |
|---|---|
| `type` values | `"chat"` (a real message), `"ack"` (server: "I saved it"), `"error"` (server: "rejected because …"). Lowercase. |
| Private vs group | Exactly one of `to` / `groupId` is set; the other is `null`. |
| `msgId` | Created by the **client (phone)** as a UUID. A resent message keeps the **same** `msgId`. |
| `from` | The server **overwrites** it with the username of the connection. A client can't pretend to be someone else. |
| `timestamp` | Milliseconds since 1970, set by the sender. |
| Size limits | `body` ≤ 2000 characters, whole message ≤ 8 KB. |

## 2. Who writes what on the server

| Part | Owner | File |
|---|---|---|
| WebSocket endpoint `/ws/{username}`, online-users list, routing to one user, disconnects | Aly | `server/main.py`, `server/connection_manager.py` |
| Checking messages + building `ack` / `error` (called from Aly's endpoint) | Fatema | `server/protocol.py` |
| Protocol 2 endpoints: `POST /send/{username}`, `GET /events/{username}` (SSE) | Fatema | `server/http_protocol.py` (to do) |
| Missed-messages endpoint `GET /missed/{username}?after=<msgId>` | Fatema | `server/http_protocol.py` (to do) |
| Database: save messages, missed messages, users, groups | Habiba | `server/db.py` (to do) |
| Group fan-out | Aly | `server/main.py` |

## 3. Functions each member provides (the "contracts")

**Aly, `ConnectionManager` (already exists):**
`connect(username, conn)`, `disconnect(username, conn)`,
`send_to(username, message) -> bool`, `is_online(username)`.
- Protocol 2 reuses it unchanged: Fatema's SSE connection object has the same
  `accept()`, `send_json()` and `close()` methods as a WebSocket. So **one manager
  holds both kinds of users**, and a P1 user can message a P2 user.

**Habiba, `server/db.py` (to do, H1/H2/H3):**
- `save_message(msg: dict) -> bool`: saves the message. Returns `True` if it is new,
  `False` if that `msgId` already exists (a resend). `msgId` is the PRIMARY KEY.
- `get_missed(username: str, after_msg_id: str | None) -> list[dict]`: all messages
  for this user (private + their groups) saved **after** that message, oldest first.
  `None` means all of them.
- `get_group_members(group_id: str) -> list[str]`: usernames in the group.

**Fatema, `server/protocol.py` (done):**
`decode(raw, sender) -> dict` (raises `ProtocolError`), `make_ack(msg_id, to)`,
`make_error(err, to)`, `encode(msg)`.

**Fatema, `client/protocol.js` (P1 done), used by Zeina's UI:**
`ChatProtocol.connect({userId, protocol: "ws" | "sse"})`, `send({to | groupId, body}) -> msgId`,
`on("message" | "ack" | "error" | "status", fn)`, `disconnect()`.
- Zeina's UI never touches WebSocket/HTTP directly.

## 4. Order of steps for every incoming chat message (server)
1. **Check** it: `protocol.decode` → on error, reply `error` and stop.
2. **Save** it: `db.save_message`. If it returns `False` (duplicate), skip step 3.
3. **Deliver** it: `manager.send_to` (or to every group member except the sender).
   If the receiver is offline, that's fine: it's saved, and offline sync delivers it later.
4. **Ack** it to the sender: `protocol.make_ack`.

Ack must be **last**. We found in testing that acking before delivering can lose a
message: if the ack fails on a closing connection, delivery is skipped, and the
resend is then treated as a duplicate.

## 5. Offline sync (Zeina Z3 + Habiba H2 + Fatema)
- The client remembers the `msgId` of the last message it received.
- On every (re)connect it calls `GET /missed/{username}?after=<that msgId>` and shows
  what comes back. This works the same for both protocols.
- Zeina's duplicate filter (Z4) drops anything whose `msgId` it already shows.

## 6. Other decisions
- Protocol 2 receiving: **SSE** (not long-polling). It's built into browsers (`EventSource`).
- Identity: the username in the URL for now. Login tokens come later with Habiba's H3.
