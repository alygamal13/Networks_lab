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
Both protocols carry **the same JSON message**; only the transport differs
(full spec: `docs/protocols.md`).
- **Message format:** always 7 fields: `msgId` (UUID from the sender),
  `type` (`chat`/`ack`/`error`), `from`, `to` **or** `groupId`, `timestamp`,
  `body`. `server/protocol.py` checks every message; a bad one gets an `error`
  reply, and the server sets `from` itself so no one can fake a sender.
- **Protocol 1: WebSocket** (`/ws/{user}`): one TCP connection, upgraded from
  HTTP once, stays open both ways; one frame = one JSON message.
- **Protocol 2: HTTP POST + SSE:** send with `POST /send/{user}` (the HTTP
  response is the ack); receive on one open `GET /events/{user}` stream.
  SSE over long-polling: built into the browser, auto-reconnects, server pushes at once.
- **ACK, no loss and no duplicates:** server saves → delivers → acks. The
  phone resends with the same `msgId` if no ack comes in 3 s; `msgId` is the
  DB primary key, so a resend is acked but never delivered twice.
- **Groups (F4):** both protocols share `route_message()`: it checks the
  sender is a member (else `NOT_MEMBER`), saves once, and sends a copy to each
  other member over their own protocol; offline members get it via `/missed`.
- **Protocol switch (F5):** `protocol.js` gives the UI the same functions for
  both protocols; switching reconnects and resends un-acked messages. P1 and
  P2 users can chat with each other.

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
- TODO: User registration + persistent history
- TODO: Group chat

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
`perf/bench_protocols.py`: our real server on loopback (no Wi-Fi), 100 messages
A → B per protocol, short (20 chars) and long (1000 chars). Bytes = send + ack
+ delivery at the application layer. Graphs: `perf/protocols_*.png`.

| Protocol | Body | Delivery A → B (ms) | Ack (ms) | Bytes / message | Not message data |
|---|---|---|---|---|---|
| P1 WebSocket | 20 chars | 0.91 | 0.96 | 506 | 32% |
| P2 HTTP + SSE | 20 chars | 1.94 | 1.85 | 882 | 61% |
| P1 WebSocket | 1000 chars | 0.81 | 0.86 | 2466 | 7% |
| P2 HTTP + SSE | 1000 chars | 1.64 | 1.55 | 2844 | 19% |

- **P1 is about 2× faster:** a small frame on an open connection, while every
  P2 send is a full HTTP request and response.
- **P2 sends about 1.7× more bytes for a short message:** the JSON is the same,
  but each POST and its response add about 330 B of headers (WebSocket: 2 to 8 B).
  The cost is fixed per message, so it hurts short messages most, and a phone's
  browser sends even more headers.
- **Conclusion:** P1 suits chat better; P2 is simpler plain HTTP but heavier and slower.

### Additional feature comparison *(Habiba, H5)*
- TODO
