# dev/ — throwaway tools for testing the protocol code (Fatema)

**This is NOT the real server.** The real server (connections, routing,
disconnects) is Aly's task, and saving messages is Habiba's. These files only
let us test `server/protocol.py` and `client/protocol.js` before those exist.

| File | What it is |
|---|---|
| `dummy_server.py` | Tiny FastAPI server: fake online-users dict + fake "DB" (a set of msgIds) |
| `test_p1.html` | Test page that uses `client/protocol.js` (Protocol 1, WebSocket) |

## Run the unit tests (from the repo root)
```bash
python3 -m unittest server/test_protocol.py -v
```

## Try Protocol 1 (from the repo root)
```bash
python3 -m venv .venv && .venv/bin/pip install fastapi "uvicorn[standard]"
.venv/bin/uvicorn dev.dummy_server:app --host 0.0.0.0 --port 8000
```
Open http://localhost:8000 in two tabs, connect as two users, send messages.
Start the server with `DROP_FIRST_ACK=1` in front of the command to watch
messages get resent when an ack is lost, and still be delivered only once.
