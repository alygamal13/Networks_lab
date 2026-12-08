"""
Unit tests for server/db.py (Habiba).

Run from the project root:
    python3 -m unittest server/test_db.py -v
Uses a throw-away database file, never your real chat.db.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))  # so "import db" works

import db


def chat(msg_id, frm="aly", to="zeina", group=None, body="hi", ts=1764500000000):
    """Build a valid message dict in the shared 7-field format."""
    return {"msgId": msg_id, "type": "chat", "from": frm, "to": to,
            "groupId": group, "timestamp": ts, "body": body}


class DbTests(unittest.TestCase):
    def setUp(self):
        # A fresh empty database for every single test.
        self.dir = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.dir.name, "test.db")
        db.init_db()

    def tearDown(self):
        self.dir.cleanup()

    # ---- H3: users --------------------------------------------------------
    def test_register_and_login(self):
        self.assertTrue(db.register_user("aly", "secret1"))
        self.assertFalse(db.register_user("aly", "other"))       # name taken
        self.assertTrue(db.verify_login("aly", "secret1"))
        self.assertFalse(db.verify_login("aly", "wrong"))
        self.assertFalse(db.verify_login("nobody", "secret1"))

    def test_password_is_not_stored_in_plain_text(self):
        db.register_user("aly", "secret1")
        conn = db.get_connection()
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
        conn.close()
        self.assertNotIn("secret1", stored)

    # ---- H1: saving + duplicates -----------------------------------------
    def test_duplicate_msgid_is_rejected(self):
        self.assertTrue(db.save_message(chat("1")))
        self.assertFalse(db.save_message(chat("1")))              # a resend
        self.assertEqual(len(db.get_history("aly", other="zeina")), 1)

    def test_sql_injection_is_just_text(self):
        evil = "x'); DROP TABLE messages;--"
        self.assertTrue(db.save_message(chat("1", body=evil)))
        self.assertEqual(db.get_history("aly", other="zeina")[0]["body"], evil)

    # ---- H2: missed messages ---------------------------------------------
    def test_missed_after_a_message(self):
        for i in "123":
            db.save_message(chat(i))
        self.assertEqual([m["msgId"] for m in db.get_missed("zeina", "1")], ["2", "3"])
        self.assertEqual([m["msgId"] for m in db.get_missed("zeina", None)], ["1", "2", "3"])
        self.assertEqual(db.get_missed("zeina", "3"), [])         # nothing new

    def test_missed_includes_own_messages_but_not_other_peoples_chats(self):
        db.save_message(chat("1", frm="aly", to="zeina"))
        db.save_message(chat("2", frm="aly", to="habiba"))        # not zeina's chat
        db.save_message(chat("3", frm="zeina", to="aly"))         # zeina's own: a 2nd device needs it
        self.assertEqual([m["msgId"] for m in db.get_missed("zeina")], ["1", "3"])

    def test_missed_includes_own_group_messages(self):
        db.create_group("g1", "team", ["aly", "zeina"])
        db.save_message(chat("1", frm="zeina", to=None, group="g1"))
        self.assertEqual([m["msgId"] for m in db.get_missed("zeina")], ["1"])

    def test_missed_includes_group_messages(self):
        db.create_group("g1", "team", ["aly", "zeina"])
        db.save_message(chat("1", to=None, group="g1"))
        self.assertEqual([m["msgId"] for m in db.get_missed("zeina")], ["1"])
        self.assertEqual(db.get_missed("habiba"), [])             # not a member

    def test_missed_message_has_all_seven_fields(self):
        db.save_message(chat("1"))
        msg = db.get_missed("zeina")[0]
        self.assertEqual(sorted(msg), sorted(
            ["msgId", "type", "from", "to", "groupId", "timestamp", "body"]))

    # ---- H3: history + groups --------------------------------------------
    def test_history_both_directions_in_order(self):
        db.save_message(chat("1", frm="aly", to="zeina"))
        db.save_message(chat("2", frm="zeina", to="aly"))
        db.save_message(chat("3", frm="aly", to="habiba"))        # other chat
        self.assertEqual([m["msgId"] for m in db.get_history("aly", other="zeina")],
                         ["1", "2"])

    def test_groups(self):
        db.create_group("g1", "team", ["aly", "zeina"])
        db.create_group("g1", "team", ["aly", "zeina"])           # twice: harmless
        self.assertEqual(sorted(db.get_group_members("g1")), ["aly", "zeina"])
        self.assertEqual(db.get_user_groups("aly"), [{"groupId": "g1", "name": "team"}])


if __name__ == "__main__":
    unittest.main()
