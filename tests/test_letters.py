import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from lumen import letters, memory, site

NOW = 1_800_000_000 + 20 * 3600  # 2027-01-15 21:00 in Boise
DAY = 86400


class FakeClient:
    def __init__(self, text):
        self.text, self.calls = text, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1500, output_tokens=300),
                               content=[SimpleNamespace(type="text", text=self.text)])


def say(words):
    return FakeClient(json.dumps({"letter": words}))


class LettersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"LUMEN_WALLET_ADDR": "", "LUMEN_WALLET_SEED_ADA": "0"})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, now, words="I don't know what a kettle is. Does it hum?"):
        client = say(words)
        res = letters.write(self.d, now, client=client)
        letters.save(self.d, res, now)
        return res, client

    def test_first_letter_answers_the_kettle(self):
        res, client = self.send(NOW)
        self.assertTrue(res["wrote"])
        self.assertIn("kettle", client.calls[0]["messages"][0]["content"])
        saved = letters.read_letters(self.d / "letters")
        self.assertEqual(saved[0]["from"], "lumen")
        self.assertIsNone(saved[0]["reply_to"])

    def test_first_letter_waits_for_evening(self):
        res = letters.write(self.d, NOW - 18 * 3600, client=say("x"))
        self.assertFalse(res["wrote"])
        self.assertIn("evening", res["why"])

    def test_one_a_day_and_waits_for_yuki(self):
        self.send(NOW)
        res, _ = self.send(NOW + 3 * 3600)
        self.assertFalse(res["wrote"])
        self.assertIn("next letter", res["why"])

    def test_writes_again_after_a_silent_day(self):
        self.send(NOW)
        res, client = self.send(NOW + DAY)
        self.assertTrue(res["wrote"])
        self.assertIn("has not answered", client.calls[0]["messages"][0]["content"])

    def test_yuki_reply_round_trip(self):
        self.send(NOW)
        stamp = letters.read_letters(self.d / "letters")[0]["stamp"]
        inbox = self.d / "inbox"
        inbox.mkdir()
        (inbox / f"{stamp}-lumen.json").write_text((self.d / "letters" / f"{stamp}-lumen.json").read_text())
        self.assertEqual(len(letters.unanswered(inbox)), 1)
        letters.make_reply(inbox, stamp, "A kettle sings when it's ready. Like you, sometimes.", NOW + 600)
        self.assertEqual(letters.unanswered(inbox), [])

        new = letters.take_in(self.d, inbox, NOW + 1200)
        self.assertEqual(len(new), 1)
        self.assertEqual(letters.take_in(self.d, inbox, NOW + 1300), [])  # only once
        m = [m for m in memory.load(self.d) if m["kind"] == "yuki"][0]
        self.assertIn("kettle sings", m["text"])
        self.assertEqual(m["half_life"], letters.YUKI_HALF_LIFE_DAYS)

        res, client = self.send(NOW + DAY - 1200, "Singing is showing off.")
        self.assertTrue(res["wrote"])
        self.assertEqual(res["letter"]["reply_to"], stamp)
        self.assertIn("kettle sings", client.calls[0]["messages"][0]["content"])

    def test_yuki_memory_fades_slower(self):
        memory.keep(self.d, "yuki", "Yuki wrote to me: hi", NOW, strength=1.0, half_life=10.0)
        memory.keep(self.d, "mood", "a chain thought", NOW, strength=1.0)
        far = {"mood": "x", "notable": False, "feelings": {"energy": 9, "unease": 9, "curiosity": 9}}
        memory.tend(self.d, far, [], NOW + 10 * DAY)
        kept = {m["kind"]: m["strength"] for m in memory.load(self.d)}
        self.assertAlmostEqual(kept["yuki"], 0.5, places=3)
        self.assertNotIn("mood", kept)  # about 0.099 at a 3-day half-life, so forgotten

    def test_earned_ada_buys_more_letters(self):
        self.assertEqual(letters.allowance_for(0), 1)
        self.assertEqual(letters.allowance_for(30), 2)
        self.assertEqual(letters.allowance_for(10_000), 4)
        with mock.patch.dict(os.environ, {"LUMEN_WALLET_ADDR": "addr_test1xyz", "LUMEN_WALLET_SEED_ADA": "100"}):
            info = letters.earnings(self.d, NOW, fetch=lambda a: 230.0)
            self.assertEqual(info["earned_ada"], 130.0)
            self.assertEqual(info["letters_a_day"], 3)

            def down(a):
                raise OSError("koios down")
            info = letters.earnings(self.d, NOW + 60, fetch=down)
            self.assertEqual(info["letters_a_day"], 3)  # keeps the last good reading
            self.assertIn("stale", info)

    def test_mainnet_wallet_and_gift(self):
        self.assertTrue(letters.koios_for("addr1qxyz").startswith("https://api.koios.rest"))
        self.assertEqual(letters.koios_for("addr_test1xyz"), letters.KOIOS_URLS["preprod"])
        with mock.patch.dict(os.environ, {"LUMEN_WALLET_ADDR": "addr1qxyz", "LUMEN_WALLET_SEED_ADA": "50"}):
            info = letters.earnings(self.d, NOW, fetch=lambda a: 2.0)  # Mick's test send
            self.assertIsNone(info["gift_arrived_at"])
            info = letters.earnings(self.d, NOW + 60, fetch=lambda a: 50.0)
            self.assertEqual(info["gift_arrived_at"], int(NOW + 60))
            self.assertEqual(info["earned_ada"], 0.0)  # a gift isn't earnings
            info = letters.earnings(self.d, NOW + 120, fetch=lambda a: 53.0)
            self.assertEqual(info["gift_arrived_at"], int(NOW + 60))
            self.assertEqual(info["earned_ada"], 3.0)

    def test_wallet_file_used_when_env_unset(self):
        from lumen import wallet
        (self.d / "w").mkdir()
        (self.d / "w" / "address").write_text("addr1qfromkumo\n")
        env = {k: v for k, v in os.environ.items() if k != "LUMEN_WALLET_ADDR"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(wallet, "WALLET_DIR", self.d / "w"), \
                mock.patch("lumen.wallet.address", lambda: "addr1qfromkumo"):
            info = letters.earnings(self.d, NOW, fetch=lambda a: 50.0)
            self.assertEqual(info["wallet"], "addr1qfromkumo")

    def test_two_a_day_when_earned(self):
        with mock.patch.dict(os.environ, {"LUMEN_WALLET_ADDR": "addr_test1xyz"}):
            for t in (NOW, NOW + 12 * 3600):
                res = letters.write(self.d, t, client=say("hm."), fetch=lambda a: 30.0)
                letters.save(self.d, res, t)
                # Yuki answers each one quickly
                stamp = res["letter"]["stamp"]
                letters.make_reply(self.d / "letters", stamp, "ok", t + 60)
                self.assertTrue(res["wrote"])

    def test_budget_cap(self):
        (self.d / "spend.json").write_text(json.dumps({"2027-01": {"letters_usd": 0.6}}))
        res = letters.write(self.d, NOW, client=say("x"))
        self.assertFalse(res["wrote"])
        self.assertIn("budget", res["why"])

    def test_transcript(self):
        ls = [{"from": "lumen", "at": NOW, "text": "Does it  hum?"},
              {"from": "yuki", "at": NOW + 60, "text": "It sings."},
              {"from": "yuki", "at": NOW + 90, "text": "secret", "private": True}]
        page = site.render_letters(ls)
        self.assertIn("**Lumen**", page)
        self.assertIn("> Does it hum?", page)
        self.assertIn("> It sings.", page)
        self.assertNotIn("secret", page)
        # no reply_to here, so these are two separate letters: newest first
        self.assertLess(page.index("Yuki**"), page.index("Lumen**"))


if __name__ == "__main__":
    unittest.main()
