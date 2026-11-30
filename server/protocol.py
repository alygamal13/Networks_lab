"""
protocol.py — Application-layer message format (Fatema: F1, F2, F3).

This module is the single place that knows the RULES of our message format.
It does NOT open sockets, route messages or touch the database: those belong
to the core server (Aly, A3) and the database (Habiba, H1). Both protocols
(P1 WebSocket and P2 HTTP+SSE) call the same functions here, so a message is
checked and built in exactly the same way whichever protocol carried it.

Full description of the format: docs/protocols.md
"""

import json
import time
from typing import Any, Dict, Optional, Union

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Every message must contain exactly these 7 fields (unused ones are null).
FIELDS = ("msgId", "type", "from", "to", "groupId", "timestamp", "body")

# Allowed values for the "type" field.
TYPE_CHAT = "chat"    # a real chat message (client -> server -> client)
TYPE_ACK = "ack"      # server confirms it received + saved a message
TYPE_ERROR = "error"  # server rejects a message and says why
CLIENT_TYPES = {TYPE_CHAT}  # the only type a client is allowed to send

SERVER_NAME = "server"   # value of "from" in ack / error messages
MAX_BODY_CHARS = 2000    # longest allowed chat text
MAX_MESSAGE_BYTES = 8 * 1024  # largest allowed encoded message (8 KB)

Message = Dict[str, Any]


class ProtocolError(Exception):
    """Raised when an incoming message breaks the protocol rules.

    `code` is a short machine-readable reason (e.g. "BAD_FIELD"),
    `msg_id` is the msgId of the bad message if we could read it.
    """

    def __init__(self, code: str, detail: str, msg_id: Optional[str] = None):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.msg_id = msg_id


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def now_ms() -> int:
    """Current time in milliseconds since 1970 (used for 'timestamp')."""
    return int(time.time() * 1000)


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


# ---------------------------------------------------------------------------
# Decoding + validation (incoming messages)
# ---------------------------------------------------------------------------

def decode(raw: Union[str, bytes], sender: Optional[str] = None) -> Message:
    """Turn raw text received from the network into a CHECKED chat message.

    Steps: size check -> JSON parse -> set "from" -> field/type rules.
    `sender` is the username that owns the connection the message came on.
    When given, it REPLACES whatever "from" the client wrote, so a client
    can never pretend to be someone else.
    Raises ProtocolError if anything is wrong, so the caller can reply
    with make_error(...) instead of crashing.
    """
    if isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
    else:
        raw_bytes = raw

    # 1) Size check first, so we never parse huge payloads.
    if len(raw_bytes) > MAX_MESSAGE_BYTES:
        raise ProtocolError("TOO_LARGE", f"message is over {MAX_MESSAGE_BYTES} bytes")

    # 2) Must be valid JSON and a JSON object ({...}).
    try:
        msg = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProtocolError("BAD_JSON", "message is not valid JSON")
    if not isinstance(msg, dict):
        raise ProtocolError("BAD_JSON", "message must be a JSON object")

    # 3) The server decides who the sender is, not the client.
    if sender is not None:
        msg["from"] = sender

    # 4) Check the rules of the format.
    validate_chat(msg)
    return msg


def validate_chat(msg: Message) -> None:
    """Check that `msg` is a correct chat message sent by a client.

    Raises ProtocolError on the first broken rule.
    """
    # Try to read the msgId early so error replies can refer to it.
    msg_id = msg.get("msgId") if _is_non_empty_str(msg.get("msgId")) else None

    # All 7 fields must be present (value may be null where allowed).
    missing = [f for f in FIELDS if f not in msg]
    if missing:
        raise ProtocolError("MISSING_FIELD", f"missing field(s): {', '.join(missing)}", msg_id)

    # No unknown extra fields: keeps encapsulation strict and predictable.
    extra = [k for k in msg if k not in FIELDS]
    if extra:
        raise ProtocolError("BAD_FIELD", f"unknown field(s): {', '.join(extra)}", msg_id)

    if msg_id is None:
        raise ProtocolError("BAD_FIELD", "'msgId' must be a non-empty string")

    if msg["type"] not in CLIENT_TYPES:
        raise ProtocolError("BAD_TYPE", f"clients may only send type 'chat', got {msg['type']!r}", msg_id)

    if not _is_non_empty_str(msg["from"]):
        raise ProtocolError("BAD_FIELD", "'from' must be a non-empty string", msg_id)

    # Exactly ONE destination: private (to) XOR group (groupId).
    has_to = msg["to"] is not None
    has_group = msg["groupId"] is not None
    if has_to == has_group:
        raise ProtocolError("BAD_FIELD", "exactly one of 'to' or 'groupId' must be set", msg_id)
    if has_to and not _is_non_empty_str(msg["to"]):
        raise ProtocolError("BAD_FIELD", "'to' must be a non-empty string", msg_id)
    if has_group and not _is_non_empty_str(msg["groupId"]):
        raise ProtocolError("BAD_FIELD", "'groupId' must be a non-empty string", msg_id)

    # bool is a subclass of int in Python, so exclude it explicitly.
    if not isinstance(msg["timestamp"], int) or isinstance(msg["timestamp"], bool):
        raise ProtocolError("BAD_FIELD", "'timestamp' must be an integer (ms since epoch)", msg_id)

    if not _is_non_empty_str(msg["body"]):
        raise ProtocolError("BAD_FIELD", "'body' must be a non-empty string", msg_id)
    if len(msg["body"]) > MAX_BODY_CHARS:
        raise ProtocolError("TOO_LARGE", f"'body' is over {MAX_BODY_CHARS} characters", msg_id)


# ---------------------------------------------------------------------------
# Building + encoding (outgoing messages)
# ---------------------------------------------------------------------------

def make_ack(msg_id: str, to: Optional[str]) -> Message:
    """Build the ack the server sends back after it has SAVED message `msg_id`.

    The ack carries the msgId of the message it confirms, so the sender
    knows exactly which pending message it can stop resending.
    """
    return {
        "msgId": msg_id,
        "type": TYPE_ACK,
        "from": SERVER_NAME,
        "to": to,
        "groupId": None,
        "timestamp": now_ms(),
        "body": None,
    }


def make_error(err: ProtocolError, to: Optional[str] = None) -> Message:
    """Build the error message the server sends back for a rejected message."""
    return {
        "msgId": err.msg_id,
        "type": TYPE_ERROR,
        "from": SERVER_NAME,
        "to": to,
        "groupId": None,
        "timestamp": now_ms(),
        "body": f"{err.code}: {err.detail}",
    }


def encode(msg: Message) -> str:
    """Turn a message dict into the compact JSON text we put on the network.

    separators=(",", ":") removes spaces -> fewer bytes per message.
    ensure_ascii=False keeps Arabic/emoji text readable (sent as UTF-8).
    """
    return json.dumps(msg, separators=(",", ":"), ensure_ascii=False)


def encoded_size(msg: Message) -> int:
    """Number of bytes `msg` takes on the network (used for metrics / F6)."""
    return len(encode(msg).encode("utf-8"))
