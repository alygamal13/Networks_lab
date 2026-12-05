## Client design and offline sync (Zeina, Z1–Z6)

### Overview
- The client is a mobile-first web app (plain HTML, CSS and JavaScript, no framework) served by the FastAPI server. Phones open `http://<laptop-IP>:8000`; nothing is installed.
- The code is split by responsibility: `main.js` (start, login, protocol switch), `sync.js` (reconnect and missed messages), `state.js` (chat logs, duplicate filter, unread counts), `ui.js` (drawing), `auth.js` (login and register form), `api.js` (HTTP calls), `utils.js` (helpers), `mock-server.js` (test-only fake server).
- Layering: the screen never touches a socket. Chat messages go only through `protocol.js` (`connect`, `send` and the events `message`, `ack`, `status`, `error`), so the UI behaves the same on both protocols. `api.js` makes the plain HTTP requests (register, login, users, groups, missed messages).

### Chat screen (Z1, Z2)
- One screen at a time on a phone (chat list, then chat); both side by side on a laptop.
- A separate chat log per user and per group. A message goes to its log by `groupId` (group) or by the other person's name (one-to-one), so group messages never appear in one-to-one chats.
- Sending shows the message at once with a clock; the server's ACK turns it into a tick. The tick means "the server stored it", not "read".
- Text is shown with `textContent`, never `innerHTML`, so HTML typed in a message is displayed as text. Messages are sent exactly as typed (quotes, backslashes, Arabic, line breaks); Shift+Enter makes a new line; the limit is 2000 characters.
- Redraws are batched once per frame, so a burst of messages does not freeze the phone.

### Auto-reconnect and offline sync (Z3)
- When the connection closes, the client retries after 0.5 s, then 1, 2 and 4 s, and keeps retrying every 4 s. The cap keeps recovery fast for the demo.
- It reconnects immediately when the browser reports Wi-Fi is back or the phone screen turns on, so nothing needs to be touched.
- After every (re)connect it asks `GET /missed/<user>?after=<msgId of the newest message received>`. With no `after` (first load) it receives the full history.
- If that request fails, the "newest message" marker is not moved forward, so the next reconnect asks again from the old point and no gap is skipped.
- Messages sent while offline stay pending (clock); `protocol.js` resends them until the ACK arrives.

### No loss, no duplicates (Z4)
- The sender's phone creates the `msgId`, so a resent message keeps the same id and the server can recognise it.
- `state.js` keeps a set of every `msgId` already shown; a second copy (live and again in the missed-messages answer) is dropped. If the dropped copy is my own pending message, it counts as the ACK.
- Messages are ordered by the sender's timestamp inside the message (ties: `msgId`), so every phone and every reload shows the same order.
- Switching protocol keeps the same set and marker, so the sync after a switch only adds what is missing.

### Extra features, UI side (Z5)
- **Registration and login:** one form for both; the password is sent only in the request and is never stored by the client (only the username and the server's reply are kept for the session). After login the client loads the history the server keeps for the user (`GET /missed/<user>` without `after`), so a new device shows the existing chats.
- **Group chat:** a dialog to name a group and tick members; group messages show the sender's name; the chat list shows groups next to users.
  - The phone creates the group id and sends it with the member list (the creator is always a member), so the server can deliver group messages to every member.
- **Unread counts:** a per-user "last read" time is remembered in the browser. Opening a chat or replying marks it read; messages that arrive while logged out or offline count as unread. On a first login in a browser, existing history counts as read.

### Testing
- An automated test (`client/tests/test_client_mock.py`) runs two users in headless Chrome against an in-browser mock server, on both protocols: send and receive, ticks, offline and reconnect, a flaky network that drops and repeats messages, groups, protocol switch, login. 46 of 46 checks pass.
- It found two real bugs: ordering differed between phones when the server's order number was used, and a redraw flag could be overwritten when messages for two chats arrived in the same frame.

### Known limits
- Online dots come from polling the user list every 5 s, so they can lag (the protocol has no "user joined" message), and they only show if the server's user list includes an online flag.
- The read marker lives in one browser, not on the server, so a new device shows old messages as read.
- Ordering depends on the phones' clocks being roughly right.
- The tick does not mean "delivered to the other phone" or "read".
