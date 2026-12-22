import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lumen import held, x

NOW = 1800000000
DAY = 86400
KEYS = {"api_key": "k", "api_secret": "s", "token": "t", "token_secret": "u"}


class FakeX:
    def __init__(self, tweet=None):
        self.calls, self.tweet = [], tweet

    def __call__(self, method, path, keys, body=None, extra=None):
        self.calls.append((path, body))
        if path == "/2/media/upload":
            return json.dumps({"data": {"id": "77"}})
        if isinstance(self.tweet, Exception):
            raise self.tweet
        return json.dumps({"data": {"id": str(len(self.calls)), "text": body["text"]}})


class XTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "talks").mkdir()
        (self.d / "talks/t1.json").write_text(json.dumps({"turns": [
            {"from": "yuki", "text": "hello there.\n\nhow is the *chain* today?"},
            {"from": "lumen", "text": "Quiet. Don't pass that on. I leaned."}]}))
        self.face = self.d / "face.png"
        self.face.write_bytes(b"png")
        self.a = {"source": "talks/t1.json", "face": True, "parts": [
            {"who": "Yuki", "text": "hello there.\n\nhow is the *chain* today?"},
            {"who": "Lumen", "text": "Quiet. … I leaned."}]}
        self.b = {"source": "talks/t1.json", "parts": [{"who": "Lumen", "text": "I leaned."}]}
        self.items = [("01-a", self.a), ("02-b", self.b)]

    def go(self, send, now=NOW):
        return x.post(self.d, self.items, KEYS, now, send=send, face=self.face)

    def test_text_and_word_for_word(self):
        self.assertEqual(x.text_of(self.a), "Yuki: hello there.\n\nhow is the chain today?\n\nLumen: Quiet. … I leaned.")
        self.assertEqual(x.problems(self.a, [self.d]), [])
        for part in ({"who": "Lumen", "text": "I reached."}, {"who": "Yuki", "text": "I leaned."},
                     {"who": "Lumen", "text": "I leaned. … Quiet."}, {"who": "Lumen", "text": "…"}):
            self.assertTrue(x.problems({"source": "talks/t1.json", "parts": [part]}, [self.d]), part)

    def test_private_talks_and_banned_words_refused(self):
        with mock.patch.object(held, "HELD_TALKS", frozenset({"t1"})):
            self.assertIn("private", x.problems(self.b, [self.d])[0])
        for words in ("see https://a.b", "hi @someone", "a Sprite", "addr1qxyz"):
            self.assertIn("link", x.problems({"source": "talks/t1.json", "parts": [{"who": "Lumen", "text": words}]},
                                             [self.d])[0])

    def test_one_a_day_in_order_with_face(self):
        s = FakeX()
        self.assertIn("Posted 01-a", self.go(s))
        self.assertEqual([c[0] for c in s.calls], ["/2/media/upload", "/2/tweets"])
        self.assertEqual(s.calls[1][1]["media"], {"media_ids": ["77"]})
        self.assertEqual(self.go(s), "Already posted today.")
        self.assertIn("Posted 02-b", self.go(s, NOW + DAY))
        self.assertEqual(self.go(s, NOW + 2 * DAY), "The queue is empty.")
        self.assertEqual(len(s.calls), 3)

    def test_unclear_send_stops_until_resolved(self):
        with self.assertRaises(SystemExit):
            self.go(FakeX(x.Unclear("timeout")))
        s = FakeX()
        with self.assertRaises(SystemExit):
            self.go(s, NOW + DAY)
        self.assertEqual(s.calls, [])
        x.resolve(self.d, True, NOW)
        self.assertIn("Posted 02-b", self.go(s, NOW + DAY))

    def test_refused_send_can_be_tried_again(self):
        with self.assertRaises(SystemExit):
            self.go(FakeX(x.Refused("too long")))
        self.assertIn("Posted 01-a", self.go(FakeX()))

    def test_real_queue_reads(self):
        items = x.queue()
        self.assertTrue(items)
        for name, item in items:
            self.assertIsNone(x.BANNED.search(x.text_of(item)), name)
            self.assertLessEqual(len(x.text_of(item)), x.MAX_CHARS)

    def test_signature(self):  # expected value checked against oauthlib
        h = x.sign("POST", "https://api.x.com/2/tweets", KEYS, nonce="n", stamp=123)
        self.assertIn(f'oauth_signature="{SIG}"', h)


SIG = "18EHS%2BTkW2c5B%2BoR8uJfGDdHXOE%3D"

if __name__ == "__main__":
    unittest.main()
