"""
Unit tests for server/protocol.py (Fatema).

Run from the project root:
    python3 -m unittest server/test_protocol.py -v
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))  # so "import protocol" works

import protocol as p


def good_chat(**changes):
    """A valid private chat message; pass keyword args to change fields."""
    msg = {
        "msgId": "3f2b8c1e-9d4a-4c11-b7e2-5a0c9e1d2f10",
        "type": "chat",
        "from": "fatema",
        "to": "zeina",
        "groupId": None,
        "timestamp": 1764500000000,
        "body": "Hi Zeina!",
    }
    msg.update(changes)
    return msg


class DecodeTests(unittest.TestCase):
    def assertRejected(self, msg_or_raw, code):
        raw = msg_or_raw if isinstance(msg_or_raw, str) else json.dumps(msg_or_raw)
        with self.assertRaises(p.ProtocolError) as ctx:
            p.decode(raw)
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    def test_valid_private_chat(self):
        self.assertEqual(p.decode(json.dumps(good_chat())), good_chat())

    def test_valid_group_chat(self):
        msg = good_chat(to=None, groupId="team")
        self.assertEqual(p.decode(json.dumps(msg)), msg)

    def test_bytes_input_and_arabic_text(self):
        msg = good_chat(body="مرحبا 👋")
        self.assertEqual(p.decode(p.encode(msg).encode("utf-8")), msg)

    def test_sender_overrides_from(self):
        msg = p.decode(json.dumps(good_chat(**{"from": "someone_else"})), sender="fatema")
        self.assertEqual(msg["from"], "fatema")

    def test_sender_fills_missing_from(self):
        msg = good_chat()
        del msg["from"]
        self.assertEqual(p.decode(json.dumps(msg), sender="fatema")["from"], "fatema")

    def test_not_json(self):
        self.assertRejected("hello", "BAD_JSON")

    def test_json_but_not_object(self):
        self.assertRejected("[1, 2]", "BAD_JSON")

    def test_missing_field(self):
        msg = good_chat()
        del msg["timestamp"]
        err = self.assertRejected(msg, "MISSING_FIELD")
        self.assertEqual(err.msg_id, msg["msgId"])  # error can refer to the message

    def test_unknown_field(self):
        self.assertRejected(good_chat(extra=1), "BAD_FIELD")

    def test_client_cannot_send_ack(self):
        self.assertRejected(good_chat(type="ack"), "BAD_TYPE")

    def test_both_to_and_group(self):
        self.assertRejected(good_chat(groupId="team"), "BAD_FIELD")

    def test_neither_to_nor_group(self):
        self.assertRejected(good_chat(to=None), "BAD_FIELD")

    def test_empty_body(self):
        self.assertRejected(good_chat(body="   "), "BAD_FIELD")

    def test_body_too_long(self):
        self.assertRejected(good_chat(body="a" * (p.MAX_BODY_CHARS + 1)), "TOO_LARGE")

    def test_message_too_large(self):
        self.assertRejected("x" * (p.MAX_MESSAGE_BYTES + 1), "TOO_LARGE")

    def test_bad_timestamp(self):
        self.assertRejected(good_chat(timestamp="now"), "BAD_FIELD")
        self.assertRejected(good_chat(timestamp=True), "BAD_FIELD")

    def test_missing_msg_id(self):
        self.assertRejected(good_chat(msgId=""), "BAD_FIELD")


class BuildTests(unittest.TestCase):
    def test_ack_has_all_fields_and_same_msg_id(self):
        ack = p.make_ack("abc", "fatema")
        self.assertEqual(set(ack), set(p.FIELDS))
        self.assertEqual(ack["type"], "ack")
        self.assertEqual(ack["msgId"], "abc")
        self.assertEqual(ack["from"], "server")

    def test_error_message(self):
        err = p.ProtocolError("BAD_FIELD", "oops", "abc")
        out = p.make_error(err, "fatema")
        self.assertEqual(set(out), set(p.FIELDS))
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["body"], "BAD_FIELD: oops")

    def test_encode_is_compact(self):
        self.assertNotIn(" ", p.encode({"a": 1, "b": [1, 2]}))

    def test_encoded_size_counts_utf8_bytes(self):
        self.assertEqual(p.encoded_size({"b": "é"}), len('{"b":"é"}'.encode("utf-8")))


if __name__ == "__main__":
    unittest.main()
