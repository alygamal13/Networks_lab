"""
End-to-end test: the REAL server + the database working together (Habiba).

Run from the project root:
    python3 -m unittest server/test_server_db.py -v
Checks: save on send, no duplicate delivery, offline sync, register/login, history.
"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import db

# main.py creates the tables when imported, so point the DB at a temp file first.
_tmp = tempfile.TemporaryDirectory()
db.DB_PATH = os.path.join(_tmp.name, "import.db")

from fastapi.testclient import TestClient
import main


def chat(msg_id, frm="aly", to="zeina", body="hello"):
    return {"msgId": msg_id, "type": "chat", "from": frm, "to": to, "groupId": None,
            "timestamp": int(time.time() * 1000), "body": body}


class ServerDbTests(unittest.TestCase):
    def setUp(self):
        # Fresh empty database for every test (other test files also change
        # db.DB_PATH, so we set it again here instead of trusting import time).
        self._dir = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self._dir.name, "e2e.db")
        db.init_db()
        # "with TestClient(...)" makes all fake phones share ONE event loop,
        # like the real server (without it, two WebSockets would not see each other).
        self._tc = TestClient(main.app)
        self.client = self._tc.__enter__()

    def tearDown(self):
        self._tc.__exit__(None, None, None)
        self._dir.cleanup()

    def test_offline_message_is_saved_and_synced_via_missed(self):
        # zeina is OFFLINE; aly sends over Protocol 2 (HTTP POST).
        r = self.client.post("/send/aly", json=chat("m1", body="are you there?"))
        self.assertEqual(r.json()["type"], "ack")
        # zeina comes back and asks for what she missed.
        missed = self.client.get("/missed/zeina").json()
        self.assertEqual([m["msgId"] for m in missed], ["m1"])
        # ...with the last msgId she has, she gets nothing new.
        self.assertEqual(self.client.get("/missed/zeina?after=m1").json(), [])

    def test_resend_is_acked_but_stored_once(self):
        m = chat("dup1", body="once")
        self.assertEqual(self.client.post("/send/aly", json=m).json()["type"], "ack")
        self.assertEqual(self.client.post("/send/aly", json=m).json()["type"], "ack")
        ids = [x["msgId"] for x in self.client.get("/history/aly?with=zeina").json()]
        self.assertEqual(ids.count("dup1"), 1)

    def test_online_receiver_gets_message_over_websocket_and_it_is_saved(self):
        with self.client.websocket_connect("/ws/zeina") as zeina:
            with self.client.websocket_connect("/ws/aly") as aly:
                import json
                aly.send_text(json.dumps(chat("ws1", body="live")))
                self.assertEqual(zeina.receive_json()["msgId"], "ws1")  # delivered live
                self.assertEqual(aly.receive_json()["type"], "ack")     # then acked
        self.assertIn("ws1", [m["msgId"] for m in self.client.get("/missed/zeina").json()])

    def test_register_login_history_groups(self):
        c = self.client
        self.assertEqual(c.post("/register", json={"username": "habiba", "password": "pw12"}).status_code, 200)
        self.assertEqual(c.post("/register", json={"username": "habiba", "password": "pw12"}).status_code, 409)
        self.assertEqual(c.post("/login", json={"username": "habiba", "password": "pw12"}).status_code, 200)
        self.assertEqual(c.post("/login", json={"username": "habiba", "password": "bad!"}).status_code, 401)
        users = {u["username"]: u["online"] for u in c.get("/users").json()}
        self.assertIn("habiba", users)
        self.assertFalse(users["habiba"])  # registered but not connected -> offline
        with c.websocket_connect("/ws/habiba"):
            users = {u["username"]: u["online"] for u in c.get("/users").json()}
            self.assertTrue(users["habiba"])  # connected -> online
        self.assertEqual(c.get("/history/habiba").status_code, 400)  # needs ?with= or ?group=
        c.post("/groups", json={"groupId": "team", "name": "Team", "members": ["habiba", "aly"]})
        self.assertEqual(c.get("/groups/habiba").json(), [{"groupId": "team", "name": "Team"}])


if __name__ == "__main__":
    unittest.main()
