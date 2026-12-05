# Client (phone web app)

Mobile-friendly chat page served by the FastAPI server. Phones open `http://<laptop-IP>:8000`.

The screen never talks to the server directly for chat messages: it uses `protocol.js` (Fatema), which handles both protocols, message format, ACKs and resending.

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

```bash
cd client
python -m http.server 8000
```

1. Open `http://localhost:8000/?mock` in two tabs.
2. Register a user in tab 1. In tab 2, log out (it opens as the last user), then register a second user.
3. Chat. The "Mock server" pill (bottom left) simulates going offline or a flaky network.

Mock mode fakes the network (WebSocket, SSE and HTTP), so the real `protocol.js` runs on top of it.

## Run it with the real server

The server serves this folder at `/`. Open `http://<laptop-IP>:8000` on each phone.

While the server has no login endpoint yet, the login screen lets you in with just a username.

## Server endpoints the screen uses (besides protocol.js)

All paths are in `js/api.js` (`ENDPOINTS`), so they can be changed in one place.

| Request | Purpose |
|---|---|
| `POST /api/register`, `POST /api/login` | `{username, password}` → `{username}` |
| `GET /api/users` | `[{username, online}]` |
| `GET /api/groups?user=<me>` | `[{groupId, name, members}]` |
| `POST /api/groups` | `{name, members, creator}` → `{groupId, name, members}` |
| `GET /missed/<me>?after=<msgId>` | Chat messages for me saved after that msgId (no `after` = full history) |

## Automated test

`tests/test_client_mock.py` runs two users in headless Chrome on both protocols: send/receive, offline sync, sending while offline, flaky network (loss, lost ACKs, duplicates), reload, HTML injection, groups, protocol switch, start-chat box, logout/login (46 checks).

```bash
pip install playwright
python -m playwright install chromium
python client/tests/test_client_mock.py
```
