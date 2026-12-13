[README_Habiba_reviewed.md](https://github.com/user-attachments/files/36285654/README_Habiba_reviewed.md)
# Real-Time Client–Server Messaging System
**CSEN 503 · Winter 2026**  
**Team:** Aly · Fatema · Zeina · Habiba

## 1. System architecture — Network, link and transport layers
- **Topology:** one laptop runs the server; team members' phones are clients using a mobile-friendly web page. Devices connect through the same local Wi-Fi/hotspot in a star topology.
- **Addressing and discovery:** the server listens on `0.0.0.0:8000` so it can accept connections on the laptop's network interfaces. At startup, it reports the laptop's LAN IPv4 address; clients open that address in their browsers. No DNS service is required.
- **Link layer:** IEEE 802.11 Wi-Fi carries traffic between each phone and the access point. A message travels phone → access point → laptop/server → access point → recipient phone.
- **Network layer:** the hotspot assigns private IPv4 addresses through DHCP. All devices must be on a network that permits device-to-device traffic; some campus Wi-Fi networks use client isolation.
- **Transport layer:** both application protocols use TCP. TCP provides an ordered, reliable byte stream while a connection is active. WebSocket keeps one bidirectional TCP connection open; HTTP POST uses a request/response connection and SSE keeps a server-to-client stream open.
- **Concurrent clients:** FastAPI/Uvicorn with Python `asyncio` handles multiple connections. Each connection waits asynchronously for its own events, allowing the event loop to serve other clients.
- **Connection management and routing:** `server/connection_manager.py` tracks active WebSocket and SSE connections. `server/main.py` validates, stores, routes and acknowledges messages. A disconnected client is removed without intentionally stopping other clients.
- **Reliability across disconnections:** TCP alone cannot deliver while a phone is offline. The application therefore stores messages, uses acknowledgements and stable message IDs, and retrieves missed messages after reconnection (Sections 2–3).

## 2. Implementation — Application-layer protocols and message format
Both protocols carry the **same JSON message schema**. They differ in the transport/application mechanism used to send and receive it. Full details and examples are in `docs/protocols.md`.

### Shared message encapsulation
Every message contains these seven fields; unused destination fields are `null`:
- `msgId`: client-generated UUID identifying one message. A retry reuses the same ID.
- `type`: `chat`, `ack`, or `error`.
- `from`: sender username; the server replaces it with the username associated with the connection.
- `to`: recipient username for a private message; `null` for a group message.
- `groupId`: group identifier for a group message; `null` for a private message.
- `timestamp`: message creation time in milliseconds since the Unix epoch.
- `body`: message text for `chat`, `null` for `ack`, or an error description for `error`.

**Validation rules:** a chat message must have non-empty `msgId`, `from` and `body`; exactly one of `to` and `groupId` must be set; the body is limited to 2,000 characters and the encoded message to 8 KB. Invalid input is rejected with an error response.

### Protocol 1 — WebSocket (P1)
- Endpoint: `ws://<laptop-IP>:8000/ws/{username}`.
- The browser establishes one WebSocket connection and keeps it open in both directions.
- Each WebSocket text frame carries one complete JSON message.
- Client → server: `chat`. Server → client: incoming `chat`, `ack`, or `error`.
- The persistent bidirectional connection suits frequent two-way chat messages.

### Protocol 2 — HTTP POST + Server-Sent Events (P2)
- **Send:** `POST /send/{username}` with the shared JSON message in the request body. The HTTP response contains the acknowledgement (`200`) or an error (`400`).
- **Receive:** `GET /events/{username}` opens an SSE stream (`text/event-stream`). Each event contains the message ID as its event ID and the JSON message as its data.
- SSE is used instead of repeated polling because the browser's `EventSource` API maintains a stream and the server can push events as they arrive.
- P2 allows sending with ordinary HTTP requests while receiving through a server-push stream.

### Acknowledgements, retries and duplicate prevention
1. The client creates a UUID `msgId`, sends the message and keeps it pending until acknowledged.
2. The server validates and saves the message before delivery, then acknowledges it.
3. If no acknowledgement arrives within the retry interval (3 seconds) or the connection drops, the client resends the same message with the same `msgId`.
4. SQLite defines `msg_id` as the messages table's primary key. A repeated ID is ignored by storage, is not delivered again, but is acknowledged again.
5. Offline recipients receive stored messages through the missed-message endpoint after reconnecting.

**Protocol comparison:** the same payload is used for both protocols. WebSocket sends a small frame over an already-open bidirectional connection. P2 sends each message as a full HTTP request and returns an HTTP response, so it has additional header and request/response overhead. Measured results are in Section 4.

## 3. Additional functionality
### Feature 1 — User registration and persistent message history
- **What it provides:** users can register and log in; messages are stored in SQLite so a user can retrieve private or group conversation history on another device or after restarting the server.
- **Storage design:** `server/db.py` creates/uses `chat.db` with four tables: `users`, `messages`, `groups`, and `group_members`. `server/create_tables.py` can initialize the schema; the server also initializes it at startup. The database file is local and excluded from Git.
- **Password handling:** passwords are not stored as plaintext. The backend generates a random salt and stores a PBKDF2-HMAC-SHA256 hash (100,000 iterations). Login recomputes the hash and compares it using `hmac.compare_digest`.
- **Persistence and history:** each accepted chat message is saved before delivery. `GET /history/{username}?with=<other>` retrieves a private conversation; `?group=<groupId>` retrieves a group conversation. Both directions are returned in database save order.
- **Offline synchronization:** `GET /missed/{username}?after=<msgId>` returns relevant private messages (sent to or by the user) and group messages saved after the supplied message ID, oldest first. Omitting `after` retrieves all relevant messages.
- **Duplicate protection:** `msg_id` is the primary key. `INSERT OR IGNORE` makes a repeated message ID a no-op; the caller can acknowledge the retry without delivering a second copy.
- **Main design decision:** use a single local SQLite database and a stable client-generated message ID. This keeps setup simple for a local-network project while supporting persistence and idempotent retries.
- **Known limitations:** usernames in request URLs are not authenticated with session tokens, so this is a LAN demonstration rather than production-grade account security. SQLite operations are synchronous and may block the event loop briefly under heavier load.

### Feature 2 — Group chat
- **What it provides:** a user can create a group and send one message to all other members.
- **Data design:** `groups` stores group IDs and names; `group_members` stores membership. A group message sets `groupId` and sets `to` to `null`.
- **Message flow:** the server checks that the sender belongs to the group, saves the message once, and sends one copy to each other member. A member who is offline can retrieve the message later through the missed-message endpoint.
- **Main design decision:** store one logical message, then fan it out to recipients. This avoids storing separate independent copies of the original message while still delivering to each online member.
- **Known limitations:** group membership and group creation are handled by the project backend without a full invitation/administration workflow. The measured group comparison is a loopback server-side test, not a Wi-Fi or large-scale network test.

### Server monitoring dashboard
- `GET /dashboard` displays live server metrics; `GET /metrics` returns the same data as JSON.
- The dashboard refreshes once per second and displays active connections, inbound/outbound message and byte rates, totals, duplicate count and uptime.
- Rates use a rolling 10-second window. Byte counts measure encoded JSON chat messages; they exclude acknowledgements and HTTP/TCP/IP headers.
- Active connections include WebSocket and SSE clients.

## 4. Performance evaluation
All measurements below are from the included benchmark scripts and recorded result files. They were run against the real application server using loopback on the test machine, so they characterize server/protocol behavior and **do not measure Wi-Fi distance or real phone-network performance**.

### Experiment A — Scalability
- **Method:** `perf/bench_scalability.py`; 1, 4 and 16 simultaneous WebSocket clients; 50 messages per client, paced at one message every 20 ms; temporary database; loopback.
- **Metric:** average, 95th-percentile and maximum message latency, plus lost-message count.

| Clients | Average (ms) | p95 (ms) | Maximum (ms) | Lost |
|---:|---:|---:|---:|---:|
| 1 | 2.68 | 4.19 | 4.67 | 0 |
| 4 | 4.16 | 6.40 | 7.28 | 0 |
| 16 | 5.41 | 9.33 | 12.56 | 0 |

- **Interpretation:** increasing clients from 1 to 16 increased average latency from 2.68 ms to 5.41 ms, while the recorded test had no message loss. The result suggests the tested server handled this workload with a moderate latency increase. It does not establish performance beyond the tested setup.

### Experiment B — Application protocol comparison
- **Method:** `perf/bench_protocols.py`; 100 sequential messages from user A to user B per protocol, with 20-character and 1,000-character bodies; real server, temporary database and loopback.
- **Metrics:** send-to-ack latency, sender-to-recipient delivery latency, delivery p95, and application-layer bytes per message. Network headers are excluded.

| Protocol | Body | Send → ACK (ms) | A → B (ms) | Delivery p95 (ms) | Total bytes |
|---|---:|---:|---:|---:|---:|
| WebSocket | 20 chars | 0.96 | 0.91 | 1.82 | 506 |
| HTTP + SSE | 20 chars | 1.85 | 1.94 | 2.94 | 882 |
| WebSocket | 1,000 chars | 0.86 | 0.81 | 1.22 | 2,466 |
| HTTP + SSE | 1,000 chars | 1.55 | 1.64 | 1.88 | 2,844 |

- **Interpretation:** in this test, WebSocket had lower latency and fewer application-layer bytes. For a short message, HTTP + SSE used 882 bytes versus 506 for WebSocket, mainly because each POST and response adds HTTP overhead. These loopback results are not a guarantee of the same ratios on phones or Wi-Fi.

### Experiment C — Group-chat functionality comparison
- **Method:** `perf/bench_groups.py`; 50 sequential group messages for each group size, using Protocol 1, the real server, a temporary database and loopback.
- **Metrics:** number of recipient copies, average delivery latency to one member, time until all members receive the message, ACK latency, and server bytes out per message.

| Members | Copies/message | To one member (ms) | To all (ms) | ACK (ms) | Bytes out/message |
|---:|---:|---:|---:|---:|---:|
| 2 | 1 | 1.87 | 1.87 | 1.92 | 167 |
| 4 | 3 | 2.13 | 2.21 | 2.24 | 500 |

- **Interpretation:** increasing the group from 2 to 4 members increased outbound copies from 1 to 3 and bytes out from 167 to 500 per message. Time to reach all members increased from 1.87 ms to 2.21 ms (about 18%). The server saves the logical message once and sends one copy to each other member. This is a small loopback experiment, not a large-group or Wi-Fi benchmark.

## 5. Repository structure and running the project
- `server/` — FastAPI server, connection manager, protocol handlers, database, accounts and metrics.
- `client/` — mobile-friendly HTML/CSS/JavaScript client and protocol/synchronization code.
- `docs/` — protocol specification, design decisions, additional-feature notes and client notes.
- `perf/` — benchmark scripts, recorded CSV/Markdown results and generated graphs.

**Run locally**
1. Use Python 3.10 or newer and install dependencies: `python -m pip install -r requirements.txt`.
2. From the repository root, start the server with `python server/main.py` (or use the documented launch configuration for your environment).
3. Connect the laptop and phones to the same Wi-Fi/hotspot, ensuring client isolation is disabled. Open `http://<laptop-LAN-IP>:8000` on each phone.
4. Open `http://<laptop-LAN-IP>:8000/dashboard` to view server metrics.

**Important:** the exact environment, network and dependencies should be tested on the evaluation laptop and phones before the TA session. The project specification requires a live demo within five minutes and an oral defense; each member should be able to locate and explain their contribution.
