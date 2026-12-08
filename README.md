# Real-Time Client-Server Messaging System
CSEN 503 — Winter 2026

**Team:** Fatema · Aly · Zeina · Habiba

A WhatsApp-style chat app on a local Wi-Fi network: one laptop runs the
server, each team member's phone is a client (a mobile web page).

---

## How to run
1. Install Python 3.10+.
2. From the repo root, create a virtual environment and install the libraries:
   ```
   python3 -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. `cd server` then `python main.py`
4. The server prints its address, e.g. `http://192.168.1.5:8000`.
   Open it on a phone connected to the **same Wi-Fi**.

**If the phone can't connect:**
- macOS: click **Allow** when asked "accept incoming network connections",
  or check System Settings → Network → Firewall → Options.
  Windows: allow Python on *Private* networks.
- Campus Wi-Fi may block device-to-device traffic → use a phone hotspot.

## Repository structure
```
/server   Python server (FastAPI + SQLite)
/client   HTML/CSS/JS web client opened on the phones
/docs     Design document (PDF)
/perf     Performance test scripts and results
```

---

## 1. Network / Link layer  *(Aly)*
- **Topology:** star network on one Wi-Fi access point (a router or a phone
  hotspot). The laptop runs the server; the 4 phones are clients. All devices
  get private IPv4 addresses from the access point's DHCP
  (e.g. `172.20.10.x` on an iPhone hotspot, `192.168.x.x` on a home router).
- **Link layer:** every frame goes over 802.11 Wi-Fi through the access point.
  A phone-to-phone message crosses the air **twice**
  (phone → AP → laptop, then laptop → AP → phone), so signal quality at both
  ends affects latency (measured in section 6, near vs far).
- **Discovery:** no DNS or mDNS. At start-up the server prints its own LAN
  address (`get_lan_ip()` in `server/main.py`), and phones open
  `http://<laptop-IP>:8000`.
  - `get_lan_ip()` "connects" a UDP socket to 8.8.8.8: no packet is sent; the OS
    only picks the outgoing interface, whose address we read.
- **Binding:** the server listens on `0.0.0.0:8000` (all interfaces), not
  `127.0.0.1`, which would only accept the laptop itself.
- **Problems found and fixes:**
  - Campus Wi-Fi uses *client isolation* (devices can't reach each other) →
    we demo on a phone hotspot.
  - The macOS firewall blocks incoming connections by default → allow Python
    once (see *How to run*).

## 2. Transport layer  *(Aly)*
- **TCP everywhere.** WebSocket, HTTP and SSE all run on TCP, which gives
  ordered, error-checked delivery and retransmission on a live connection.
  We did not use UDP: a chat must not lose or reorder messages, and TCP does
  that for us.
- **Connections per phone:**
  - Protocol 1: one long-lived TCP connection (HTTP upgraded to WebSocket),
    used in both directions.
  - Protocol 2: one long-lived SSE stream (server → phone) plus a short HTTP
    POST per message sent (phone → server).
- **Many clients at once:** `uvicorn` + Python `asyncio`, one thread, one
  event loop.
  - Each connection is a coroutine; `await ws.receive_text()` pauses only that
    phone's handler, so the loop keeps serving the others.
  - No locks needed: only one coroutine runs at a time, so the shared
    online-users dictionary is never edited by two at once.
- **Online users (`server/connection_manager.py`):** a dictionary
  `username → connection`. It is the only code that adds, removes or sends on
  connections, and it holds both WebSocket and SSE users (same
  `accept / send_json / close` methods), so P1 and P2 users can chat.
  - A phone that reconnects **replaces** its old connection, and the old one is closed.
  - `disconnect()` removes a user only if the connection is still the current
    one, so a late close of an old socket can't log out the new one.
- **Routing (`route_message()` in `server/main.py`):** check → save →
  deliver → ACK, shared by both protocols.
  - Private: send to `to`. Group: send to every member from
    `db.get_group_members()` except the sender (fan-out).
  - Offline receiver: nothing is lost, because the message is already saved;
    it arrives through offline sync.
- **Graceful disconnects:** a closed page or lost Wi-Fi ends that phone's
  loop (`WebSocketDisconnect`), and a `finally` block removes only that user.
  A failed send to a dead socket also removes only that user, and
  `send_to()` never raises, so one broken phone never affects the others.
  SSE streams send a heartbeat every 15 s to notice phones that vanished.
- **Why TCP alone is not enough:** TCP only guarantees delivery while the
  connection is alive. When a phone loses Wi-Fi mid-send, the application
  layer takes over (ACK + resend + unique `msgId` + database, sections 3–5).
- **Known limit:** SQLite calls are blocking and run on the event loop, so
  while one message is being saved, the others wait. At our scale this costs
  little (16 clients: 5.4 ms average, section 6). A larger system would move
  database work to a thread pool.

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
   - **Client:** a mobile-first web page (HTML, CSS, JavaScript) served by the server; phones open `http://<laptop-IP>:8000`, nothing to install. One chat log per user and per group. Text is shown with `textContent`, so typed HTML stays plain text.
   - **Layering:** the screen never touches a socket. Chat goes only through `protocol.js` (`connect`, `send`, events `message`, `ack`, `status`, `error`), so both protocols look the same to the UI and the protocol switch is one `connect()` call.
   - **Delivered tick:** a sent message shows a clock; the server's ACK turns it into a tick (stored, not read).
   - **Auto-reconnect:** on `"closed"` the client retries after 0.5, 1, 2, then every 4 s, and at once when Wi-Fi returns or the screen turns on.
   - **Offline sync:** after every reconnect it calls `GET /missed/<user>?after=<newest msgId received>`; with no `after` (at login) it loads the full history. If the call fails, the marker stays where it was, so no gap is skipped.
   - **No loss:** unsent messages stay pending, and `protocol.js` resends them with the same `msgId` until the ACK arrives.
   - **No duplicates:** the client remembers every `msgId` it has shown and drops any second copy (live and missed, resends, protocol switch).
   - **Order:** by the sender's timestamp (ties: `msgId`), so every phone and every reload shows the same order.
   - **Extra features, UI side:** register/login screen; group dialog (the phone creates the group id, and the creator is always a member).
   - **Testing:** headless-Chrome tests with two users on both protocols (46 checks, mock server), and with three users on the real server, including a server restart.
   - **Limits:** online dots refresh every 5 s; ordering assumes the phones' clocks are roughly right.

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

### Network metrics *(Aly, A6)*
**Tools**
- `client/perf.html` (phones): open `http://<laptop-IP>:8000/perf.html`. The
  phone sends N messages **to itself**, one at a time, over Protocol 1. Each
  message goes phone → Wi-Fi → server (check, save, route) → Wi-Fi → phone.
  - Round-trip time is measured with the phone's own clock, so phone and laptop
    clocks don't need to match. One-way ≈ round trip ÷ 2.
- `perf/bench_scalability.py` (laptop): starts our real server with a
  temporary database and runs 1, 2, 4, 8 and 16 WebSocket clients at once
  (50 messages each, one every 20 ms). It runs on loopback, so it measures the
  **server's** work without Wi-Fi. Results go to `perf/results_scalability.md`.

**Metric 1: Latency** (1 phone, near the access point, 50 messages)

| Avg (ms) | Median (ms) | p95 (ms) | Min / Max (ms) | Lost |
|---|---|---|---|---|
| TODO | TODO | TODO | TODO | TODO |

**Metric 2: Near vs far from the access point** (same phone, 50 messages)

| Position | Avg (ms) | Median (ms) | p95 (ms) | Lost |
|---|---|---|---|---|
| Near (≈1 m) | TODO | TODO | TODO | TODO |
| Far (TODO m, walls) | TODO | TODO | TODO | TODO |

- TODO: one sentence explaining the difference (weaker signal → lower Wi-Fi
  rate and more link-layer retransmissions → higher and less stable latency).

**Metric 3: Scalability**
- 1 vs 4 phones (all running `perf.html` at the same time):

| Phones | Avg (ms) | p95 (ms) | Lost |
|---|---|---|---|
| 1 | TODO | TODO | TODO |
| 4 | TODO | TODO | TODO |

- Server only, laptop loopback (`perf/bench_scalability.py`, MacBook Pro,
  50 messages per client, one every 20 ms):

| Clients | Messages | Avg (ms) | Median (ms) | p95 (ms) | Max (ms) |
|---|---|---|---|---|---|
| 1 | 50 | 2.68 | 3.02 | 4.19 | 4.67 |
| 2 | 100 | 3.78 | 3.58 | 5.3 | 6.75 |
| 4 | 200 | 4.16 | 4.2 | 6.4 | 7.28 |
| 8 | 400 | 4.4 | 4.41 | 7.34 | 10.25 |
| 16 | 800 | 5.41 | 5.38 | 9.33 | 12.56 |

- From 1 to 16 clients (16× the load, 800 messages/s) the average latency
  only doubled (2.7 → 5.4 ms) and no message was lost. The server is not the
  bottleneck at our scale, so the Wi-Fi tests above show the real cost.
  The small rise comes from messages waiting their turn on the single event
  loop, mostly behind the blocking SQLite saves (section 2, known limit).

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

