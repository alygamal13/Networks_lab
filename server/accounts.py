"""
accounts.py - HTTP endpoints for registration, login, history and groups.
Owner: Habiba (H3).

Spec: "Additional functionalities" -> user registration + persistent storage
with full history across devices, and group chat.

Endpoints (all JSON):
    POST /register          {username, password}          -> 200 / 409 name taken
    POST /login             {username, password}          -> 200 / 401 wrong
    GET  /users                         -> [{"username": "aly", "online": true}, ...]
    GET  /history/{username}?with=<other>   or   ?group=<groupId>
    POST /groups            {groupId, name, members:[..]} -> 200
    GET  /groups/{username}                               -> [{groupId, name}, ...]

Note: the username in the URL is not yet proven by a token (decisions.md
section 6 says tokens come later), so anyone who knows a username can ask
for its history. Fine for a LAN demo; say so honestly in the oral defense.
"""

import re
from typing import List

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import db

# Letters, digits, underscore; 1-30 characters. Keeps URLs and the DB clean.
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,30}$")


class Credentials(BaseModel):
    username: str
    password: str


class NewGroup(BaseModel):
    groupId: str
    name: str
    members: List[str]


def make_router(manager) -> APIRouter:
    """manager = the server's ConnectionManager (Aly, A3): the live list of
    who is connected right now, over either protocol. /users uses it to say
    who is online."""
    router = APIRouter()

    @router.post("/register")
    async def register(c: Credentials):
        if not USERNAME_RE.match(c.username):
            raise HTTPException(400, "username: 1-30 letters, digits or _")
        if len(c.password) < 4:
            raise HTTPException(400, "password must be at least 4 characters")
        if not db.register_user(c.username, c.password):
            raise HTTPException(409, "username already taken")
        return {"ok": True, "username": c.username}

    @router.post("/login")
    async def login(c: Credentials):
        if not db.verify_login(c.username, c.password):
            raise HTTPException(401, "wrong username or password")
        return {"ok": True, "username": c.username}

    @router.get("/users")
    async def users():
        # Registered users come from the database (Habiba); "online" comes
        # from the connection manager (Aly), so the chat header and the
        # contact list show who is connected right now.
        return [{"username": u, "online": manager.is_online(u)}
                for u in db.list_users()]

    @router.get("/history/{username}")
    async def history(username: str, with_: str = Query(None, alias="with"),
                      group: str = None):
        # "with" is a Python keyword, so the URL's ?with= is read as with_ below.
        if group:
            return db.get_history(username, group_id=group)
        if with_:
            return db.get_history(username, other=with_)
        raise HTTPException(400, "give ?with=<username> or ?group=<groupId>")

    @router.post("/groups")
    async def new_group(g: NewGroup):
        db.create_group(g.groupId, g.name, g.members)
        return {"ok": True, "groupId": g.groupId}

    @router.get("/groups/{username}")
    async def groups(username: str):
        return db.get_user_groups(username)

    return router
