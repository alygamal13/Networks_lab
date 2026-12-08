"""
main.py — Entry point of the chat server.
Owner: Aly (tasks A2, A3, A4)

What this file does:
  1. Creates the FastAPI app (an HTTP + WebSocket server).
  2. Accepts WebSocket connections at /ws/{username}  — one per phone.
  3. Routes every incoming message to the user in its "to" field.
  4. Serves the HTML client from the /client folder.
  5. When run directly, prints the laptop's Wi-Fi address for the phones.

Run (from the /server folder):
    python main.py
"""

import socket
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

import accounts  # register / login / history / groups endpoints (Habiba, H3)
import db  # SQLite database: save messages, missed messages (Habiba, H1/H2)
import metrics  # live counters + /dashboard page (Habiba, H4)
import http_protocol  # Protocol 2: HTTP POST + SSE (Fatema, F2)
import protocol  # message format rules (Fatema, F1/F3)
from connection_manager import ConnectionManager

PORT = 8000
CLIENT_DIR = Path(__file__).resolve().parent.parent / "client"

app = FastAPI(title="CSEN503 Chat Server")
manager = ConnectionManager()
stats = metrics.Metrics()  # message/byte counters for the dashboard (Habiba, H4)
db.init_db()  # create chat.db + its 4 tables if missing (Habiba, H1)


# ---------------------------------------------------------------------------
# Steps 2 + 3 for EVERY checked chat message, whichever protocol carried it
# (P1 WebSocket below, P2 HTTP in http_protocol.py). One shared function
# means both protocols save and route messages in exactly the same way.
# ---------------------------------------------------------------------------
async def route_message(msg: dict) -> None:
    stats.record_received(msg)  # H4: count it, whatever happens next

    # Step 1b — GROUP CHECK (Fatema, F4): the sender must be a member of the
    # group. A group that doesn't exist has no members, so it fails too.
    # Done BEFORE saving, so a rejected message is never stored and can't
    # come back through /missed. Both protocols turn this error into an
    # "error" reply instead of an ack.
    members = None
    if msg["groupId"] is not None:
        members = db.get_group_members(msg["groupId"])
        if msg["from"] not in members:
            raise protocol.ProtocolError(
                "NOT_MEMBER", f"you are not in group {msg['groupId']!r}", msg["msgId"])

    # Step 2 — SAVE (Habiba, H1).
    # save_message returns False when this msgId is already stored = a resend.
    # Then we do NOT deliver again (no duplicates); the caller still acks it
    # (see docs/decisions.md section 4).
    if not db.save_message(msg):
        stats.record_duplicate()  # H4
        return

    # Step 3 — DELIVER.
    # Group: every member except the sender (Aly, A5 — group fan-out), reusing
    # the member list from the check above. Private: the one "to" user.
    if members is not None:
        receivers = [m for m in members if m != msg["from"]]
    else:
        receivers = [msg["to"]]

    # Send to each receiver one after the other. send_to() never raises:
    # a dead connection only removes THAT user (A4), so one broken phone
    # can't stop the message from reaching the other members.
    for receiver in receivers:
        delivered = await manager.send_to(receiver, msg)
        if delivered:
            stats.record_delivered(msg)  # H4
        else:
            # Receiver offline: it is already saved in step 2, so they get it
            # through offline sync (db.get_missed) when they reconnect.
            print(f"    {msg['from']} -> {receiver}: receiver offline")


# ---------------------------------------------------------------------------
# Protocol 2 (Fatema, F2): HTTP POST /send + SSE /events + GET /missed
# ---------------------------------------------------------------------------
# get_missed=db.get_missed turns on GET /missed/{username}?after=<msgId>
# (offline sync, Habiba H2): it was answering 503 until the database existed.
app.include_router(http_protocol.make_router(manager, route_message,
                                             get_missed=db.get_missed))

# Registration, login, full history and groups (Habiba, H3).
# manager is passed in so GET /users can say who is online right now (Aly).
app.include_router(accounts.make_router(manager))

# Live metrics: GET /metrics (JSON) + GET /dashboard (page) (Habiba, H4).
app.include_router(metrics.make_router(manager, stats))


# ---------------------------------------------------------------------------
# Protocol 1 — WebSocket endpoint: one copy of this function runs for EACH
# connected phone
# ---------------------------------------------------------------------------
@app.websocket("/ws/{username}")
async def chat_socket(ws: WebSocket, username: str):
    await manager.connect(username, ws)

    try:
        while True:
            # "await" pauses only THIS phone's handler until it sends
            # something; all other phones keep being served meanwhile.
            raw = await ws.receive_text()

            # Step 1 — CHECK (Fatema, F1): the message must follow our format
            # (docs/protocols.md). decode() also sets "from" to the owner of
            # this connection, so a client can never pretend to be someone else.
            # A bad message gets an "error" reply instead of crashing this connection.
            # Steps 2 + 3 — SAVE and DELIVER (shared with Protocol 2) are inside
            # the try too: route_message() raises NOT_MEMBER for a group the
            # sender isn't in (F4), which gets the same "error" reply.
            try:
                msg = protocol.decode(raw, sender=username)
                await route_message(msg)
            except protocol.ProtocolError as err:
                await ws.send_text(protocol.encode(protocol.make_error(err, username)))
                continue

            # Step 4 — ACK (Fatema, F3), always LAST: tells the sender's phone
            # to stop resending this msgId. Acking before delivering can lose
            # messages (docs/decisions.md section 4).
            await ws.send_text(protocol.encode(protocol.make_ack(msg["msgId"], username)))

    except WebSocketDisconnect:
        pass  # normal: the phone closed the page or lost Wi-Fi
    finally:
        # Runs however the loop ended, so a broken phone never stays
        # in the online list and never affects other users (task A4).
        manager.disconnect(username, ws)


# ---------------------------------------------------------------------------
# Serve the web client at http://<laptop-IP>:8000/
# Must be registered AFTER the routes above so it doesn't hide them.
# ---------------------------------------------------------------------------
app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="client")


def get_lan_ip() -> str:
    """Find this laptop's IP address on the Wi-Fi network (task A2).

    Connecting a UDP socket sends no packets; it just makes the OS choose
    which network interface it would use, and we read that interface's IP.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    print(f"\n  Phones on the same Wi-Fi open:  http://{get_lan_ip()}:{PORT}\n")
    # host="0.0.0.0" = listen on ALL network interfaces, so other devices
    # (the phones) can connect, not just this laptop.
    uvicorn.run(app, host="0.0.0.0", port=PORT)
