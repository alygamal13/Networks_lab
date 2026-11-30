# Open questions — need team agreement (Fatema)

My code uses the **[PROPOSAL]** answers below so it can run today.
Each one is kept in one place, so changing it later is small.

| # | Question | Ask | My proposal | Where it is in my code |
|---|---|---|---|---|
| 1 | Final message format + `type` values (`chat`, `ack`, `error`). Is `to` null for group messages? | Everyone | As in `docs/protocols.md` | `server/protocol.py` (FIELDS, TYPE_*) |
| 2 | Who creates `msgId`? | Habiba (H1 primary key), Zeina (Z4) | The client creates a UUID v4, so a resend keeps the same ID | `client/protocol.js` → `newMsgId()` |
| 3 | Who writes the `/ws` endpoint: Aly (A3) or me (F1)? | Aly | Aly owns connections + routing; I give him `protocol.decode / make_ack / make_error / encode` | — |
| 4 | Is there ONE routing function that works for both protocols, e.g. `deliver(user, message)`? | Aly | Yes, so a P1 user can message a P2 user | — |
| 5 | How does the server know who the user is (`?user=` now; later login token)? | Aly (A3), Habiba (H3) | `?user=<name>` for now | `client/protocol.js` → `buildWsUrl()` |
| 6 | Server order: save → deliver → ack (found in testing that ack-before-deliver can lose messages) | Aly, Habiba | save → deliver → ack | `docs/protocols.md` §2 |
| 7 | Function names the UI calls | Zeina (Z2) | `connect / send / on("message"/"ack"/"error"/"status") / disconnect` | `client/protocol.js` header |
| 8 | How the client asks for missed messages on reconnect (Z3) | Zeina, Habiba (H2) | Not decided. For P2, SSE's `Last-Event-ID` can do it | — |
| 9 | SSE or long-polling for Protocol 2? | Everyone | SSE | `docs/protocols.md` §4 |
| 10 | Max message size (2000 chars body / 8 KB total)? | Habiba (DB column), Zeina (input limit) | 2000 / 8 KB | `MAX_BODY_CHARS` in both files |
