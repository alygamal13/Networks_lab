"""
Tests for server/metrics.py (Habiba, H4).

Run from the project root:
    python -m unittest server/test_metrics.py -v
Uses a throw-away database, never your real chat.db.
"""
import json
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
import metrics
import protocol


def chat(msg_id, to="zeina", group=None, body="hello"):
    return {"msgId": msg_id, "type": "chat", "from": "aly",
            "to": None if group else to, "groupId": group,
            "timestamp": int(time.time() * 1000), "body": body}


class MetricsUnitTests(unittest.TestCase):
    """The Metrics class on its own, no server."""

    def test_counts_and_bytes(self):
        m = metrics.Metrics()
        msg = chat("1")
        size = protocol.encoded_size(msg)
        m.record_received(msg)
        m.record_delivered(msg)
        m.record_duplicate()
        snap = m.snapshot(active_connections=3)
        self.assertEqual(snap["activeConnections"], 3)
        self.assertEqual(snap["totals"], {"received": 1, "delivered": 1, "duplicates": 1,
                                          "bytesIn": size, "bytesOut": size})
        # 1 message in the last 10 seconds -> 0.1 per second
        self.assertEqual(snap["messagesInPerSec"], 0.1)
        self.assertEqual(snap["bytesInPerSec"], round(size / 10, 1))

    def test_old_events_leave_the_rate_but_stay_in_totals(self):
        m = metrics.Metrics()
        m.record_received(chat("1"))
        # Pretend the event happened 11 seconds ago (outside the 10 s window).
        t, kind, size = m._recent[0]
        m._recent[0] = (t - 11, kind, size)
        snap = m.snapshot(0)
        self.assertEqual(snap["messagesInPerSec"], 0)
        self.assertEqual(snap["totals"]["received"], 1)


class MetricsServerTests(unittest.TestCase):
    """The real server: are messages counted on both protocols?"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self._dir.name, "metrics.db")
        db.init_db()
        main.stats.__init__()                   # fresh counters for every test
        self._tc = TestClient(main.app)
        self.client = self._tc.__enter__()

    def tearDown(self):
        self._tc.__exit__(None, None, None)
        self._dir.cleanup()

    def get_metrics(self):
        r = self.client.get("/metrics")
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_http_send_to_offline_user_is_received_not_delivered(self):
        self.client.post("/send/aly", json=chat("m1"))
        t = self.get_metrics()["totals"]
        self.assertEqual((t["received"], t["delivered"]), (1, 0))

    def test_resend_counts_as_duplicate(self):
        m = chat("dup")
        self.client.post("/send/aly", json=m)
        self.client.post("/send/aly", json=m)
        t = self.get_metrics()["totals"]
        self.assertEqual((t["received"], t["duplicates"]), (2, 1))

    def test_websocket_delivery_and_active_connections(self):
        with self.client.websocket_connect("/ws/zeina") as zeina:
            with self.client.websocket_connect("/ws/aly") as aly:
                self.assertEqual(self.get_metrics()["activeConnections"], 2)
                aly.send_text(json.dumps(chat("ws1")))
                zeina.receive_json()                      # delivered
                aly.receive_json()                        # ack
                t = self.get_metrics()["totals"]
                self.assertEqual((t["received"], t["delivered"]), (1, 1))
                self.assertGreater(t["bytesOut"], 0)

    def test_group_message_counts_one_delivery_per_member(self):
        db.create_group("g", "team", ["aly", "zeina", "fatema"])
        with self.client.websocket_connect("/ws/zeina") as zeina:
            with self.client.websocket_connect("/ws/fatema") as fatema:
                self.client.post("/send/aly", json=chat("g1", group="g"))
                zeina.receive_json()
                fatema.receive_json()
        t = self.get_metrics()["totals"]
        self.assertEqual((t["received"], t["delivered"]), (1, 2))

    def test_endpoints_answer(self):
        r = self.client.get("/metrics").json()
        for key in ("activeConnections", "messagesInPerSec", "bytesInPerSec", "totals"):
            self.assertIn(key, r)
        page = self.client.get("/dashboard")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Server metrics", page.text)


if __name__ == "__main__":
    unittest.main()
