"""
connection_manager.py — Keeps track of which users are online.
Owner: Aly (tasks A3, A4)

The server keeps ONE open WebSocket (a TCP connection) per online user.
This class stores those connections and is the only place that adds,
removes, or sends on them, so the rest of the server never touches
raw sockets directly.
"""

from fastapi import WebSocket


class ConnectionManager:
    def __init__(self) -> None:
        # username -> that user's open WebSocket connection.
        # A plain dict is safe: asyncio runs one coroutine at a time on a
        # single thread, so two connections never edit it at the same instant.
        self.online: dict[str, WebSocket] = {}

    async def connect(self, username: str, ws: WebSocket) -> None:
        """Accept a new connection and mark the user as online."""
        await ws.accept()

        # If this user already had a connection (e.g. the phone reconnected
        # before the old one timed out), replace it and close the old one.
        old = self.online.get(username)
        self.online[username] = ws
        if old is not None:
            try:
                await old.close()
            except Exception:
                pass  # old socket was already dead — nothing to do

        print(f"[+] {username} connected    | online: {self.count()}")

    def disconnect(self, username: str, ws: WebSocket) -> None:
        """Remove a user — but only if `ws` is still their CURRENT connection.

        Without this check, an old dying connection could remove the user
        right after they reconnected on a new one.
        """
        if self.online.get(username) is ws:
            del self.online[username]
            print(f"[-] {username} disconnected | online: {self.count()}")

    async def send_to(self, username: str, message: dict) -> bool:
        """Send a message to one user.

        Returns True if it was sent, False if the user is offline or their
        connection failed. A failed send only removes THAT user (task A4);
        every other connection keeps working.
        """
        ws = self.online.get(username)
        if ws is None:
            return False
        try:
            await ws.send_json(message)
            return True
        except Exception:
            self.disconnect(username, ws)
            return False

    def is_online(self, username: str) -> bool:
        return username in self.online

    def online_users(self) -> list[str]:
        return list(self.online.keys())

    def count(self) -> int:
        return len(self.online)
