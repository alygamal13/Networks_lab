"""
http_protocol.py — Protocol 2: HTTP POST for sending + SSE for receiving.
Owner: Fatema (task F2)

How Protocol 2 works (full description: docs/protocols.md, section 4):
  - SEND:    the phone makes one HTTP request per message:
                 POST /send/{username}   body = the chat message (JSON)
             The HTTP RESPONSE is the ACK (or the error). No separate ack.
  - RECEIVE: the phone keeps ONE long HTTP response open:
                 GET /events/{username}  (Server-Sent Events, text/event-stream)
             and the server writes each incoming message into it as an event.
  - MISSED:  GET /missed/{username}?after=<msgId> returns the messages the
             user missed while offline (used by both protocols).

Why this file never touches the online-users list directly:
  Aly's ConnectionManager stores one "connection" per user and only calls
  three methods on it: accept(), send_json(message) and close().
  SSEConnection below has those same three methods, so the manager stores
  P2 users exactly like P1 (WebSocket) users without any change. That's
  why a P1 user can send to a P2 user and the other way round.
"""

import asyncio
from typing import Awaitable, Callable, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

import protocol

# Seconds without messages before we send a small "ping" comment. It keeps
# the connection alive and lets the server notice a phone that disappeared.
HEARTBEAT_SECONDS = 15
# Tells the browser how long to wait before reconnecting the stream (ms).
SSE_RETRY_MS = 2000

_CLOSE = object()  # marker put in the queue to end a stream


class SSEConnection:
    """One open SSE stream to one phone.

    Messages are not written to the network here: send_json() puts them in a
    queue, and the stream generator (in the /events endpoint) takes them out
    and writes them to the phone. The queue lets other phones' handlers hand
    over a message instantly, without waiting for this phone's network.
    """

    def __init__(self) -> None:
        self.queue: "asyncio.Queue[object]" = asyncio.Queue()
        self.closed = False

    async def accept(self) -> None:
        """Same method as WebSocket.accept(); nothing to do for SSE."""

    async def send_json(self, message: dict) -> None:
        """Same method as WebSocket.send_json(): queue the message for the stream."""
        if self.closed:
            # Behave like a dead WebSocket, so the manager removes this user.
            raise ConnectionError("SSE stream is closed")
        await self.queue.put(message)

    async def close(self) -> None:
        """Same method as WebSocket.close(): end the stream."""
        if not self.closed:
            self.closed = True
            await self.queue.put(_CLOSE)


def format_event(message: dict) -> str:
    """One SSE event. Format required by the SSE standard:
         id: <msgId>        -> browser remembers it (Last-Event-ID)
         data: <one line>   -> our JSON message (encode() never adds newlines)
         <empty line>       -> end of this event
    """
    return f"id: {message['msgId']}\ndata: {protocol.encode(message)}\n\n"


def make_router(
    manager,
    route_message: Callable[[dict], Awaitable[None]],
    get_missed: Optional[Callable[[str, Optional[str]], List[dict]]] = None,
) -> APIRouter:
    """Build the Protocol 2 endpoints.

    manager       -> Aly's ConnectionManager (online users)
    route_message -> main.py's shared save + deliver steps (same as Protocol 1)
    get_missed    -> Habiba's db.get_missed(username, after_msg_id); None until it exists
    """
    router = APIRouter()

    # ----- SEND: one HTTP request per message -------------------------------
    @router.post("/send/{username}")
    async def send(username: str, request: Request):
        raw = await request.body()

        # Step 1 — CHECK (same rules as Protocol 1). Bad message -> 400 + error.
        # Steps 2 + 3 — SAVE and DELIVER (shared with Protocol 1) are inside
        # the try too: route_message() raises NOT_MEMBER for a group the
        # sender isn't in (F4) -> 400 + error, never an ack.
        try:
            msg = protocol.decode(raw, sender=username)
            await route_message(msg)
        except protocol.ProtocolError as err:
            return JSONResponse(protocol.make_error(err, username), status_code=400)

        # Step 4 — ACK, last: the HTTP response itself is the ack.
        return JSONResponse(protocol.make_ack(msg["msgId"], username))

    # ----- RECEIVE: one long-lived SSE stream per phone ----------------------
    @router.get("/events/{username}")
    async def events(username: str, request: Request):
        conn = SSEConnection()
        await manager.connect(username, conn)  # now "online", like a WebSocket user

        async def stream():
            try:
                yield f"retry: {SSE_RETRY_MS}\n\n"
                while True:
                    try:
                        item = await asyncio.wait_for(conn.queue.get(), HEARTBEAT_SECONDS)
                    except asyncio.TimeoutError:
                        if await request.is_disconnected():
                            break
                        yield ": ping\n\n"  # lines starting with ":" are comments
                        continue
                    if item is _CLOSE:
                        break
                    yield format_event(item)
            finally:
                # However the stream ended (phone left, replaced by a new
                # connection, server stopping), remove ONLY this connection,
                # so other users are not affected (same as Protocol 1).
                conn.closed = True
                manager.disconnect(username, conn)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ----- MISSED MESSAGES (offline sync, both protocols) --------------------
    @router.get("/missed/{username}")
    async def missed(username: str, after: Optional[str] = None):
        if get_missed is None:
            # Habiba's database (H2) is not ready yet.
            return JSONResponse({"error": "missed messages need the database (Habiba, H2)"},
                                status_code=503)
        return JSONResponse(get_missed(username, after))

    return router
