# Application-Layer Protocols (Fatema — F1, F2, F3)

> How the protocols connect to the rest of the server (who owns what, the order
> of steps, offline sync) is in `docs/decisions.md`.

We support two application-layer protocols. Both carry **the same JSON message**;
they only differ in *how* the message travels.

| | Protocol 1 (P1) | Protocol 2 (P2) |
|---|---|---|
| Send | WebSocket frame | HTTP `POST /send/{username}` |
| Receive | Same WebSocket (server pushes) | SSE stream `GET /events/{username}` |
| Connection | One long-lived, two-way TCP connection | Short request for each send + one long-lived one-way stream |
| ACK | `ack` message on the WebSocket | The HTTP response of the POST |

---

## 1. The message format (shared by both protocols)

Every message is one JSON object with **all 7 fields always present**
(unused fields are `null`). Keeping the shape fixed makes encapsulation simple
and easy to check.

| Field | Type | Meaning |
|---|---|---|
| `msgId` | string (UUID v4) | Unique ID of the message, created by the sender's client (phone). A resend keeps the same ID. |
| `type` | string | `chat`, `ack` or `error` |
| `from` | string | Username of the sender (`"server"` for ack/error). The server overwrites it with the connection's username. |
| `to` | string or null | Receiver username (private chat). `null` for group messages. |
| `groupId` | string or null | Group ID (group chat). `null` for private messages. |
| `timestamp` | integer | Milliseconds since 1970 (Unix epoch) when the message was created |
| `body` | string or null | The text (`chat`), `null` (`ack`), or the error description (`error`) |

### Rules for a `chat` message
- `msgId`, `from`, `body` must be non-empty strings.
- **Exactly one** of `to` / `groupId` is set (private **or** group, never both, never neither).
- `body` is at most **2000 characters**; the whole encoded message is at most **8 KB**.
- `timestamp` is an integer.

### Example — private chat
```json
{"msgId":"3f2b8c1e-9d4a-4c11-b7e2-5a0c9e1d2f10","type":"chat","from":"fatema",
 "to":"zeina","groupId":null,"timestamp":1764500000000,"body":"Hi Zeina!"}
```

### Example — group chat
```json
{"msgId":"a81c...","type":"chat","from":"fatema","to":null,
 "groupId":"team","timestamp":1764500000000,"body":"Hi everyone"}
```

### Example — ack (server → sender)
```json
{"msgId":"3f2b8c1e-9d4a-4c11-b7e2-5a0c9e1d2f10","type":"ack","from":"server",
 "to":"fatema","groupId":null,"timestamp":1764500000042,"body":null}
```
The `msgId` of the ack is **the msgId of the message being confirmed**.

### Example — error (server → sender)
```json
{"msgId":"3f2b...","type":"error","from":"server","to":"fatema","groupId":null,
 "timestamp":1764500000042,"body":"BAD_FIELD: exactly one of 'to' or 'groupId' must be set"}
```
Error codes: `BAD_JSON`, `TOO_LARGE`, `MISSING_FIELD`, `BAD_TYPE`, `BAD_FIELD`, `NOT_MEMBER` (group message from someone who is not in the group, F4).

---

## 2. ACK rule — how we get "no loss, no duplicates" (F3)

1. Client creates the message with a new `msgId` and keeps it in a **pending list**.
2. Client sends it.
3. Server checks it → **saves it** (Habiba's DB, H1) → **delivers it** (Aly's
   routing, A3) → **then** sends the `ack`.
   - The ack means *"the server has it safely"*, so it must come **after** the save.
   - The ack must come **after** the delivery attempt too. Found in testing: if
     the server acks first and the sender's connection is closing, the failed
     ack can skip the delivery; the resend is then seen as a duplicate and the
     message is **never delivered** (lost).
   - If the receiver is offline, delivery waits for offline sync (Zeina Z3 /
     Habiba H2), because the message is already saved.
4. Client receives the `ack` → removes the message from pending → UI shows the
   "delivered" tick (Zeina, Z2).
5. No ack within **3 seconds** (or the connection dropped) → client **resends the
   same message with the same `msgId`**.
6. If the server already has that `msgId` (the first copy arrived, but the ack was
   lost), the DB rejects the duplicate (`msgId` is the PRIMARY KEY) and the server
   **still sends an ack** and does **not** deliver it again.

→ Resending stops **loss**; the same `msgId` + primary key stops **duplicates**.

---

## 3. Protocol 1 — WebSocket (F1)

- Endpoint: `ws://<laptop-IP>:8000/ws/{username}` (Aly's endpoint in `server/main.py`,
  which calls `protocol.decode` and `protocol.make_ack` from `server/protocol.py`).
- The username in the path tells the server who the user is (login tokens come
  later with Habiba's H3). The client builds this URL in one place (`buildWsUrl`).
- Each WebSocket **text frame = exactly one JSON message** (no extra framing
  needed: WebSocket already separates messages for us, unlike raw TCP).
- Client → server: `chat`. Server → client: `chat` (incoming), `ack`, `error`.

```
Phone A                 Server                  Phone B
   |--- chat (msgId=X) --->|                        |
   |                       |-- check, save in DB    |
   |                       |--- chat (msgId=X) ---->|
   |<----- ack (X) --------|                        |
```

## 4. Protocol 2 — HTTP POST + SSE (F2)

- Send: `POST /send/{username}`, body = the chat JSON.
  Response `200` + the `ack` JSON, or `400` + the `error` JSON.
  The HTTP response **is** the ACK (no separate ack message needed).
- Receive: `GET /events/{username}` → SSE stream (`text/event-stream`).
  Each event: `id: <msgId>` + `data: <chat JSON>`.
  Sending `msgId` as the SSE `id` means the browser automatically sends
  `Last-Event-ID` when it reconnects.
- The SSE connection is stored in Aly's `ConnectionManager` like a WebSocket (it has
  the same `accept` / `send_json` / `close` methods), so P1 and P2 users can chat.
- Code: `server/http_protocol.py` (endpoints + `SSEConnection`) and the `"sse"`
  part of `client/protocol.js`.
- Missed messages: `GET /missed/{username}?after=<msgId>` returns a JSON list of the
  messages saved after that one. It answers `503` until Habiba's `db.get_missed` exists.
- Why SSE and not long-polling: built into the browser
  (`EventSource`), one open connection, server can push immediately.

## 5. Why two protocols are interesting to compare (F6)

- P1: one TCP connection; each message has only a few bytes of WebSocket frame header.
- P2: every send is a new HTTP request with full headers (hundreds of bytes)
  → expected: P2 has a bigger size per message and higher latency.
- Measured with `perf/bench_protocols.py`: results and discussion in the README,
  section 6 "Protocol comparison" (P1 about 2× faster; P2 about 1.7× more bytes for a
  short message).
