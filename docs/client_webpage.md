# Client (phone web app)

Mobile-friendly chat page served by the FastAPI server. Phones open `http://<laptop-IP>:8000`.

The screen never talks to the server directly for chat messages: it uses `protocol.js` (Fatema), which handles both protocols, message format, ACKs and resending.

File paths in the table below are inside the `client/` folder.

## Files

| File | Owner | Job |
|---|---|---|
| `index.html` | Zeina | Page layout: login, chat list, open chat, new-group dialog |
| `css/style.css` | Zeina | Mobile-first styling; side-by-side panes on wide screens |
| `protocol.js` | Fatema | Protocol 1 (WebSocket) and Protocol 2 (HTTP POST + SSE), ACKs, resending |
| `js/main.js` | Zeina | Entry point: login, protocol switch, contacts, wires modules together |
| `js/sync.js` | Zeina | Auto-reconnect (Z3), missed messages after reconnect (Z3), passes messages to state |
| `js/state.js` | Zeina | Chat logs per user/group, duplicate filter by msgId (Z4), unread counts |
| `js/ui.js` | Zeina | All drawing, delivered tick, buttons and forms |
| `js/auth.js` | Zeina | Login/register form, remembering who is logged in |
| `js/api.js` | Zeina | HTTP calls: register, login, users, groups, missed messages (paths in one place) |
| `js/utils.js` | Zeina | Time format, safe storage, DOM helper, username check |
| `js/mock-server.js` | Zeina | Fake server inside the browser for testing (only with `?mock`) |

## Run it without the server (mock mode)

From the repository root:

```bash
cd client
python -m http.server 8000
```

1. Open `http://localhost:8000/?mock` in two tabs.
2. Register a user in tab 1. In tab 2, log out (it opens as the last user), then register a second user.
3. Chat. The "Mock server" pill (bottom left) simulates going offline or a flaky network.

Mock mode fakes the network (WebSocket, SSE and HTTP), so the real `protocol.js` runs on top of it.

## Run it with the real server

1. Start the server from the repository root as described in the main `README.md` (it listens on `0.0.0.0:8000` and serves the `client/` folder at `/`).
2. Open `http://<laptop-IP>:8000` on each phone (same Wi-Fi). Use letters, digits and `_` for usernames.
3. Register once, then log in. The password is checked by the server; a wrong password is rejected. The client never stores the password, only the username and the server's reply.

Protocol 1 or 2 is chosen with the dropdown on the chat list. Messages travel through `protocol.js`; everything else goes through the HTTP calls below.

## Server endpoints the screen uses (besides protocol.js)

All paths are in `js/api.js` (`ENDPOINTS`), so they can be changed in one place. The real server and the mock server (only with `?mock`) have different paths; `api.js` converts both replies to the same shapes.

| Real server request | Purpose |
|---|---|
| `POST /register`, `POST /login` | `{username, password}` → `{ok, username}`; errors come back as `{detail}` and are shown on the login screen |
| `GET /users` | `[{"username": "alice", "online": true}]` (the server sends an online flag; plain names are also accepted) |
| `GET /groups/<me>` | `[{groupId, name}]` |
| `POST /groups` | `{groupId, name, members}`; the phone creates the `groupId` and includes itself in `members` |
| `GET /missed/<me>?after=<msgId>` | Chat messages for me saved after that msgId (no `after` = full history) |

Mock mode uses `/api/register`, `/api/login`, `/api/users`, `/api/groups` instead, with the same fields.

If the server answers a login request with 404, 405 or 501 (no login route at all), the login screen falls back to username-only so the chat can still be tried.

## Automated test

`client/tests/test_client_mock.py` runs two users in headless Chrome on both protocols: send/receive, offline sync, sending while offline, flaky network (loss, lost ACKs, duplicates), reload, HTML injection, groups, protocol switch, start-chat box, logout/login (46 checks).

```bash
pip install playwright
python -m playwright install chromium
python client/tests/test_client_mock.py
```
