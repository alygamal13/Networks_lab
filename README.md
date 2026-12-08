# Real-Time Client-Server Messaging System
CSEN 503 — Winter 2026

**Team:** Fatema · Aly · Zeina · Habiba

A WhatsApp-style chat app on a local Wi-Fi network: one laptop runs the
server, each team member's phone is a client (a mobile web page).

## How to run
1. Python 3.10+: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`
2. `cd server && python main.py` (or ▶ on `server/main.py` in VS Code). It prints the
   address to open on phones on the **same Wi-Fi**, e.g. `http://172.20.10.2:8000`.
3. Live metrics: `/dashboard`. Phone latency test: `/perf.html`.
4. Phone can't connect? Allow Python in the macOS firewall, and use a phone hotspot
   (campus Wi-Fi blocks device-to-device traffic).

**Repository:** `server/` Python server (FastAPI + SQLite) · `client/` phone web app ·
`perf/` benchmarks + results · `docs/` design notes and this PDF.

## 1. Network / Link layer  *(Aly)*
- **Topology:** star network on one Wi-Fi access point (a phone hotspot): laptop =
  server, 4 phones = clients, private IPv4 addresses from the hotspot's DHCP (`172.20.10.x`).
- **Link layer:** 802.11 Wi-Fi; a phone-to-phone message crosses the air twice
  (phone → AP → laptop → AP → phone).
- **Discovery:** no DNS; the server prints its LAN address at start-up (`get_lan_ip()`:
  a UDP socket "connected" to 8.8.8.8 sends nothing, the OS just picks the interface).
- **Binding:** `0.0.0.0:8000` = all interfaces; `127.0.0.1` would accept only the laptop.
- **Fixes:** campus Wi-Fi isolates clients → phone hotspot; macOS firewall → allow Python once.

## 2. Transport layer  *(Aly)*
- **TCP everywhere** (WebSocket, HTTP, SSE): ordered, reliable delivery; UDP could lose or
  reorder messages. P1 = one long-lived WebSocket per phone; P2 = one SSE stream down +
  one HTTP POST per message up.
- **Many clients at once:** `uvicorn` + `asyncio`, one thread. Each connection is a
  coroutine; `await ws.receive_text()` pauses only that phone while the event loop serves
  the others. One thread → no locks needed.
- **Online users** (`server/connection_manager.py`): a dictionary `username → connection`
  for WebSocket and SSE users alike (so P1 and P2 users can chat). A reconnect replaces
  the old connection; `disconnect()` only removes the user's *current* connection.
- **Routing** (`route_message()` in `server/main.py`, both protocols): check → save →
  deliver → ack. Private → `to`; group → every member except the sender; offline → later
  via `/missed`.
- **Graceful disconnects:** a closed page or lost Wi-Fi ends only that phone's loop
  (`finally` removes it); a failed send removes only that user (`send_to()` never raises).
- **Beyond TCP:** TCP only helps while connected; lost Wi-Fi is covered by ACK + resend +
  unique `msgId` + database (sections 3–5). Limit: SQLite calls briefly block the loop.

## 3. Application layer protocols  *(Fatema)*
Both protocols carry **the same JSON message**; they only differ in how it
travels. Full specification: `docs/protocols.md`.

- **Message format (encapsulation):** one JSON object, always all 7 fields
  (unused ones are `null`): `msgId` (UUID made by the sender's phone),
  `type` (`chat` / `ack` / `error`), `from`, `to` (private) **or** `groupId`
  (group), `timestamp` (ms) and `body` (≤ 2000 characters, whole message ≤ 8 KB).
  - `server/protocol.py` checks every incoming message, whichever protocol
    carried it. A bad message (not JSON, missing or unknown field, both or
    neither of `to` / `groupId`) gets an `error` reply with a code, never a crash.
  - The server overwrites `from` with the connection's username, so a client
    can't pretend to be someone else.
- **Protocol 1: WebSocket** (`/ws/{username}`): one HTTP request is upgraded
  (`101 Switching Protocols`), then the same TCP connection stays open in both
  directions. One WebSocket text frame = one JSON message, so no extra framing
  is needed. Phone → server: `chat`. Server → phone: incoming `chat`, `ack`, `error`.
- **Protocol 2: HTTP POST + SSE (Server-Sent Events):**
  - Send: `POST /send/{username}` with the JSON as the body. **The HTTP
    response is the ack** (`200` + ack, or `400` + error).
  - Receive: `GET /events/{username}` keeps one response open
    (`text/event-stream`); each message is an event `id: <msgId>` +
    `data: <JSON>`. A `: ping` every 15 s detects phones that vanished.
  - SSE rather than long-polling: built into the browser (`EventSource`),
    reconnects by itself, and the server pushes each message at once over one
    open connection instead of the phone asking again after every message.
- **ACK design, no loss and no duplicates (F3):**
  1. The phone keeps every message in a *pending* list until its ack arrives.
  2. Server: check → **save** (SQLite) → deliver → **ack last**. The ack means
     "saved", so an offline receiver or a dropped connection can't lose it.
     (Acking before delivering was tried and could lose a message.)
  3. No ack within 3 s, or the connection dropped → the phone **resends with
     the same `msgId`**.
  4. `msgId` is the database's primary key: a resent copy is rejected, still
     acked, and never delivered twice.
- **Group messages on both protocols (F4):** `to: null` + `groupId`. Both
  protocols call the same `route_message()`, which first checks that the
  sender is a **member** of the group (otherwise a `NOT_MEMBER` error and
  nothing is saved), then saves the message once and sends a copy to every
  other member, each over their own protocol. Offline members get it through
  `/missed`.
- **Protocol switch (F5):** `client/protocol.js` hides both protocols behind
  the same functions (`connect`, `send`, `on("message")`, …), so the UI never
  knows which one is used. Switching closes one connection and opens the
  other; un-acked messages are resent on the new one. The choice is
  remembered in the browser. The server stores WebSocket and SSE users the
  same way, so a P1 user and a P2 user can chat with each other.

## 4. Client design and offline sync  *(Zeina)*
- **Client:** a mobile web page (HTML, CSS, JavaScript) served by the server, with one chat log per user and per group. Text is shown with `textContent`, so typed HTML stays plain text.
- **Layering:** the UI never touches a socket; it only uses `protocol.js` (`connect`, `send`, events `message`, `ack`, `status`), so both protocols look the same and switching is one `connect()` call.
- **Tick:** a sent message shows a clock until the server's ACK arrives (stored, not read).
- **Reconnect:** on `"closed"`, retry after 0.5, 1, 2, then every 4 s, and at once when Wi-Fi returns.
- **Offline sync:** after each reconnect, `GET /missed/<user>?after=<newest msgId>`; at login (no `after`) it loads the full history.
- **No loss, no duplicates:** pending messages are resent with the same `msgId` until acked, and the client drops any `msgId` it already shows.
- **Order:** by the sender's timestamp (ties: `msgId`), so every phone shows the same order.

## 5. Additional features  *(Habiba)*
**Feature 1: User registration + persistent message history**
- SQLite, one file `chat.db` (works offline on the local Wi-Fi). Tables: `users`,
  `messages`, `groups`, `group_members` (`server/create_tables.py`).
- `POST /register`, `POST /login`. Passwords are never stored: salted PBKDF2-SHA256
  (100,000 rounds), compared with `hmac.compare_digest`.
- Every message is saved **before** delivery. `GET /history/{user}?with=<other>` or
  `?group=<id>` returns a whole chat, so a new phone sees the full history.
- Offline sync: `GET /missed/{user}?after=<msgId>` returns everything after that message
  (to and from the user, and their groups' messages).
- No duplicates: `msg_id` is the PRIMARY KEY; a resend is ignored but still acked.
  All queries use `?` placeholders (no SQL injection).

**Feature 2: Group chat**
- Format: `groupId` set and `to` = `null`. Tables `groups` + `group_members`;
  `POST /groups`, `GET /groups/{user}`.
- The server checks the sender is a member, saves the message **once**, then sends one
  copy to every other member (fan-out in `main.py`). Offline members get it via `/missed`.

**Server metrics (H4):** `http://<laptop-IP>:8000/dashboard`, refreshed every second:
active connections (WebSocket + SSE), messages/s and bytes/s in and out (last 10 s), and
totals (received, delivered, duplicates blocked). JSON at `/metrics`.

## 6. Performance evaluation  *(Aly, Fatema, Habiba)*

### Scalability *(Aly, A6)*
`perf/bench_scalability.py`: real server, temporary database, loopback (server cost only,
no Wi-Fi); N WebSocket clients at once, 50 messages each, one every 20 ms (MacBook Pro).

| Clients | Avg (ms) | p95 (ms) | Max (ms) | Lost |
|---|---|---|---|---|
| 1 | 2.68 | 4.19 | 4.67 | 0 |
| 4 | 4.16 | 6.40 | 7.28 | 0 |
| 16 | 5.41 | 9.33 | 12.56 | 0 |

- 16× the load (800 messages/s) only doubled the latency, with nothing lost: the server
  is not the bottleneck. The rise is messages queuing on the single event loop, mostly
  behind the SQLite saves.

### Protocol comparison *(Fatema, F6)*
**Tool:** `perf/bench_protocols.py` starts our real server with a temporary
database. User A sends 100 messages to user B, one at a time, over each
protocol, with a short (20 characters) and a long (1000 characters) body. It
runs on loopback (no Wi-Fi), so the differences come from the protocols
themselves. Bytes are application-layer bytes (TCP/IP headers not counted).
Graphs: `perf/protocols_latency.png` and `perf/protocols_bytes.png`.

**Latency** (ms, average of 100 messages)

| Protocol | Body | Send → ack | A → B delivery | Delivery p95 |
|---|---|---|---|---|
| P1 WebSocket | 20 chars | 0.96 | 0.91 | 1.82 |
| P2 HTTP + SSE | 20 chars | 1.85 | 1.94 | 2.94 |
| P1 WebSocket | 1000 chars | 0.86 | 0.81 | 1.22 |
| P2 HTTP + SSE | 1000 chars | 1.55 | 1.64 | 1.88 |

**Bytes per message** (send + ack + delivery)

| Protocol | Body | Send | Ack | Delivery | Total | Not message data |
|---|---|---|---|---|---|---|
| P1 WebSocket | 20 chars | 179 | 152 | 175 | 506 | 32% |
| P2 HTTP + SSE | 20 chars | 382 | 274 | 226 | 882 | 61% |
| P1 WebSocket | 1000 chars | 1159 | 152 | 1155 | 2466 | 7% |
| P2 HTTP + SSE | 1000 chars | 1363 | 274 | 1207 | 2844 | 19% |

- **P1 is about 2× faster.** A WebSocket send is a small frame on a connection
  that is already open; a P2 send is a full HTTP request that the server must
  parse and answer with a full HTTP response.
- **P2 sends about 1.7× more bytes for a short message** (882 vs 506 B). The
  JSON is identical (171 B); the difference is headers: about 200 B on every
  POST and 120 B on its response, against 2 to 8 B per WebSocket frame.
- **The overhead matters most for short messages** (61% vs 19% of P2's bytes),
  because headers cost the same for every message, and most chat messages
  are short.
- These are **best-case numbers for P2**: the test client sends few headers,
  while a phone's browser also sends `User-Agent`, `Origin`,
  `Accept-Language`…, so on real phones P2 is heavier still.
- **Conclusion:** P1 fits a chat app better (many small messages in both
  directions). P2 is simpler and uses only plain HTTP, at the cost of more
  bytes and higher latency.

### Additional feature comparison *(Habiba, H5)*
**Group chat with 2 vs 4 members** (`perf/bench_groups.py`: real server, temporary
database, Protocol 1, loopback, 50 group messages sent one at a time).

| Members | Copies / msg | To one member (ms) | To all (ms) | Ack (ms) | Bytes out / msg |
|---|---|---|---|---|---|
| 2 | 1 | 1.87 | 1.87 | 1.92 | 167 |
| 4 | 3 | 2.13 | 2.21 | 2.24 | 500 |

- The message is checked and saved **once**, then one copy is sent per other member:
  bytes out grow 3×, but latency only about 18%.
- The ack comes after the last delivery, so the sender's tick appears slightly later
  in a bigger group.

