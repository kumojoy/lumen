import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lumen import held, x

NOW = 1800000000
DAY = 86400
KEYS = {"client_id": "c", "client_secret": "s", "access_token": "old", "refresh_token": "r1", "expires_at": 0}


class FakeX:
    def __init__(self, tweet=None):
        self.calls, self.tweet = [], tweet

    def __call__(self, method, path, keys, body=None):
        self.calls.append((path, body))
        if path == "/2/media/upload":
            return {"data": {"id": "77"}}
        if isinstance(self.tweet, Exception):
            raise self.tweet
        return {"data": {"id": str(len(self.calls)), "text": body["text"]}}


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
        return x.post(self.d, self.items, KEYS, now, send=send, face=self.face, renew=lambda k: k)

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

    def test_renewed_sign_in_is_saved_at_once(self):
        path = self.d / "keys.json"
        got = {"access_token": "new", "refresh_token": "r2", "expires_in": 7200}
        with mock.patch.object(x, "request", return_value=got) as req:
            keys = x.fresh(KEYS, path)
            self.assertIn(b"refresh_token=r1", req.call_args[0][0].data)
            self.assertEqual(x.fresh(keys, path), keys)  # still good, so not renewed again
            self.assertEqual(req.call_count, 1)
        self.assertEqual(json.loads(path.read_text())["refresh_token"], "r2")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with mock.patch.object(x, "request", side_effect=x.Refused("no")), self.assertRaises(SystemExit):
            x.fresh(KEYS, path)

    def test_sign_in_address(self):
        self.assertEqual(x.code_from("http://127.0.0.1:8765/callback?state=s&code=abc\n", "s"), "abc")
        for bad in ("http://127.0.0.1:8765/callback?state=other&code=abc", "abc",
                    "http://127.0.0.1:8765/callback?error=access_denied&state=s"):
            with self.assertRaises(SystemExit):
                x.code_from(bad, "s")


if __name__ == "__main__":
    unittest.main()
