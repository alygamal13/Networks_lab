"""
dummy_server.py — THROWAWAY test server for Fatema's protocol code.

!!! This is NOT the real server. The real server (multiple clients, routing,
!!! disconnects) is Aly's task A3, and saving messages is Habiba's H1.
!!! This file only exists so protocol.py / protocol.js can be tested before
!!! those are ready. Delete it (or keep it under /dev) once A3 exists.

What it fakes:
  - "online users"  -> a plain dict {username: websocket}   (Aly will replace)
  - "database"      -> a plain set of seen msgIds            (Habiba will replace)

Run from the project root:
    .venv/bin/uvicorn dev.dummy_server:app --host 0.0.0.0 --port 8000
Then open http://localhost:8000 (or http://<laptop-IP>:8000 on a phone).

Set DROP_FIRST_ACK=1 to drop the first ack of every message: this lets you
watch the client resend it and the server answer the duplicate with an ack
WITHOUT delivering it twice.
"""

import os
import sys
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
import protocol  # noqa: E402  (Fatema's message rules)

DROP_FIRST_ACK = os.environ.get("DROP_FIRST_ACK") == "1"

app = FastAPI()
app.mount("/client", StaticFiles(directory=ROOT / "client"), name="client")

online = {}         # FAKE for Aly's A3: username -> WebSocket
seen_ids = set()    # FAKE for Habiba's H1: msgIds already "saved"
dropped_once = set()


@app.get("/")
def test_page():
    return FileResponse(ROOT / "dev" / "test_p1.html")


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket, user: str):
    await websocket.accept()
    online[user] = websocket
    try:
        while True:
            raw = await websocket.receive_text()

            # 1) Check the message with the protocol rules.
            try:
                msg = protocol.decode(raw)
            except protocol.ProtocolError as err:
                await websocket.send_text(protocol.encode(protocol.make_error(err, user)))
                continue

            # 2) "Save" it. A msgId we already have = a resend -> do not deliver again.
            is_duplicate = msg["msgId"] in seen_ids
            seen_ids.add(msg["msgId"])
            print(f"[dummy] {user} -> {msg['to']} msgId={msg['msgId'][:8]} "
                  f"duplicate={is_duplicate} recipient_online={msg['to'] in online}", flush=True)

            # 3) Deliver BEFORE acking (private only; groups are A5), first time only.
            #    If we acked first and the sender's connection was closing, the
            #    failed ack would skip delivery, and the resend would be treated
            #    as a duplicate -> the message would be LOST. (Found in testing.)
            if not is_duplicate and msg["to"] in online:
                await online[msg["to"]].send_text(protocol.encode(msg))

            # 4) Ack last (optionally drop the first ack to test resends).
            if DROP_FIRST_ACK and msg["msgId"] not in dropped_once:
                dropped_once.add(msg["msgId"])
            else:
                await websocket.send_text(protocol.encode(protocol.make_ack(msg["msgId"], user)))
    except WebSocketDisconnect:
        pass
    finally:
        if online.get(user) is websocket:
            del online[user]
