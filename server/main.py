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

import json
import socket
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from connection_manager import ConnectionManager

PORT = 8000
CLIENT_DIR = Path(__file__).resolve().parent.parent / "client"

app = FastAPI(title="CSEN503 Chat Server")
manager = ConnectionManager()


# ---------------------------------------------------------------------------
# WebSocket endpoint — one copy of this function runs for EACH connected phone
# ---------------------------------------------------------------------------
@app.websocket("/ws/{username}")
async def chat_socket(ws: WebSocket, username: str):
    await manager.connect(username, ws)

    try:
        while True:
            # "await" pauses only THIS phone's handler until it sends
            # something; all other phones keep being served meanwhile.
            raw = await ws.receive_text()

            # Reject anything that isn't a valid JSON object with a receiver,
            # instead of crashing this connection.
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send_json({"type": "error", "body": "invalid JSON"})
                continue
            if not isinstance(msg, dict) or not msg.get("to"):
                await ws.send_json({"type": "error", "body": "missing 'to' field"})
                continue

            # The sender is whoever owns this connection — never trust
            # a "from" value typed by the client.
            msg["from"] = username

            delivered = await manager.send_to(msg["to"], msg)
            if not delivered:
                # TODO (Habiba H1/H2): save to the DB so the receiver gets it
                # through offline sync when they reconnect.
                print(f"    {username} -> {msg['to']}: receiver offline")

            # TODO (Fatema F3): send an ACK back to the sender.
            # TODO (Aly A5): if msg has "groupId", send to every group member.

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
