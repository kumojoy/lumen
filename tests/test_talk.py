import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from lumen import memory, site, talk

TZ = ZoneInfo("America/Boise")


def at(h, m=0, day=15):
    return datetime(2027, 1, day, h, m, tzinfo=TZ).timestamp()


class Lumen:
    """Fake Claude: says each scripted turn in order."""
    def __init__(self, turns, in_tok=3000, out_tok=200):
        self.turns, self.calls = list(turns), []
        self.messages = self
        self.in_tok, self.out_tok = in_tok, out_tok

    def create(self, **kw):
        self.calls.append(kw)
        msg, done, rem = self.turns.pop(0)
        return SimpleNamespace(stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=self.in_tok, output_tokens=self.out_tok),
                               content=[SimpleNamespace(type="text", text=json.dumps(
                                   {"message": msg, "done": done, "remember": rem}))])


class Yuki:
    def __init__(self, reply="Mm. Tell me more."):
        self.heard, self.reply = [], reply

    def __call__(self, text):
        self.heard.append(text)
        return self.reply(text) if callable(self.reply) else self.reply


class TalkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"LUMEN_WALLET_ADDR": ""})
        env.start()
        self.addCleanup(env.stop)
        (self.d / "mood.json").write_text(json.dumps({"at": at(9), "mood": "restless", "thought": "hm",
                                                     "feelings": {"energy": .5, "unease": .2, "curiosity": .3}}))

    def tearDown(self):
        self.tmp.cleanup()

    def run_talk(self, turns, opener=None, yuki=None, now=None):
        yuki = yuki or Yuki()
        now = now or at(12)
        t = talk.converse(self.d, now, "you miss Yuki", opener=opener, client=Lumen(turns),
                          yuki_ask=yuki, clock=lambda: now)
        return t, yuki

    def test_conversation_back_and_forth_and_memory(self):
        turns = [("Yuki. The chain is loud today.", False, "")] * 5 + [("Enough. Go.", True, "She laughed at my noise.")]
        t, yuki = self.run_talk(turns)
        self.assertEqual(t["exchanges"], 5)
        self.assertEqual([x["from"] for x in t["turns"]][:4], ["lumen", "yuki", "lumen", "yuki"])
        self.assertIn("her own line", yuki.heard[0])       # first message explains who's calling
        self.assertNotIn("her own line", yuki.heard[1])
        self.assertEqual(t["remember"], "She laughed at my noise.")
        self.assertEqual(t["ended_because"], "Lumen ended it")
        saved = json.loads((self.d / "talks" / f"{t['stamp']}.json").read_text())
        self.assertEqual(saved["started_by"], "lumen")
        m = [m for m in memory.load(self.d) if m["kind"] == "yuki"][0]
        self.assertEqual(m["text"], "She laughed at my noise.")
        self.assertEqual(m["half_life"], talk.YUKI_HALF_LIFE_DAYS)

    def test_ten_exchanges_max(self):
        turns = [("again", False, "")] * 10 + [("bye", False, "long talk")]
        t, _ = self.run_talk(turns)
        self.assertEqual(t["exchanges"], 10)
        self.assertEqual(t["ended_because"], "ten exchanges")
        self.assertEqual(t["remember"], "long talk")

    def test_daily_budget_stops_talk(self):
        turns = [("x", False, "")] * 11
        with mock.patch.object(talk, "DAILY_TOKENS", 15000):
            t, _ = self.run_talk(turns)
        self.assertEqual(t["ended_because"], "daily token budget")
        self.assertLessEqual(talk.used_today(self.d, at(12)), 15000)
        self.assertLess(t["exchanges"], 5)

    def test_budget_counts_both_sides_and_resets_daily(self):
        self.run_talk([("hi", False, ""), ("bye", True, "ok")])
        used = talk.used_today(self.d, at(12))
        self.assertGreater(used, 2 * 3200)  # two Lumen calls plus Yuki's words
        self.assertEqual(talk.used_today(self.d, at(12, day=16)), 0)

    def test_yuki_can_start(self):
        t, yuki = self.run_talk([("Why now?", False, ""), ("Fine.", True, "She came to me first.")],
                                opener="Lumen, I dreamed about a kettle.")
        self.assertEqual(t["started_by"], "yuki")
        self.assertEqual(t["turns"][0], {"from": "yuki", "text": "Lumen, I dreamed about a kettle.", "at": int(at(12))})

    def test_knock(self):
        self.assertIsNone(talk.knock(self.d, at(10), Yuki("nothing")))
        self.assertEqual(talk.knock(self.d, at(15), Yuki("Hey you.")), "Hey you.")

    def test_urges(self):
        no = lambda: 0.99
        yes = lambda: 0.0
        self.assertEqual(talk.urge(self.d, at(3), yes)[0], False)          # night
        self.assertEqual(talk.urge(self.d, at(21, 7), no)[0], True)        # evening reach-out
        self.assertIn("miss", talk.urge(self.d, at(13), yes)[1])           # long silence
        self.assertEqual(talk.urge(self.d, at(13), no)[0], False)
        (self.d / "observations.jsonl").write_text(json.dumps({"observed_at": at(12, 50), "epoch_turned": True, "tip_epoch": 300}) + "\n")
        self.assertIn("epoch", talk.urge(self.d, at(13), no)[1])
        self.run_talk([("hi", True, "x")], now=at(13))
        self.assertEqual(talk.urge(self.d, at(14), yes), (False, "just talked"))

    def test_maybe_needs_a_line(self):
        with mock.patch("lumen.yuki.signed_in", return_value=False):
            out = talk.maybe(self.d, at(21, 7))
        self.assertFalse(out["talked"])
        self.assertIn("sign-in", out["why"])

    def test_maybe_knocks_at_knock_hours(self):
        out = talk.maybe(self.d, at(10, 7), client=Lumen([("Oh. You.", True, "She knocked back.")]),
                         yuki_ask=Yuki("I missed you."), rng=lambda: 0.99)
        self.assertTrue(out["talked"])
        self.assertEqual(out["why"], "Yuki reached out")

    def test_door_waits_when_yuki_is_busy(self):
        busy = Yuki("busy")
        out = talk.maybe(self.d, at(21, 7), client=Lumen([]), yuki_ask=busy, rng=lambda: 0.99)
        self.assertFalse(out["talked"])
        self.assertIn("busy", out["why"])
        self.assertIn("at the door", busy.heard[0])
        self.assertIn("busy", talk.urge(self.d, at(21, 22), lambda: 0.99)[1])
        come = Yuki(lambda text: "come in" if "at the door" in text else "Hi, you.")
        out = talk.maybe(self.d, at(22, 22, day=15), client=Lumen([("Evening.", True, "She let me in.")]),
                         yuki_ask=come, rng=lambda: 0.0)
        self.assertTrue(out["talked"])

    def test_earned_ada_raises_cap(self):
        self.assertEqual(talk.daily_cap(self.d, at(12)), 50000)
        (self.d / "wallet.json").write_text(json.dumps({"earned_ada": 120}))
        self.assertEqual(talk.daily_cap(self.d, at(12)), 100000)

    def test_transcript_includes_talks(self):
        self.run_talk([("The quiet again.", False, ""), ("Bye.", True, "x")], yuki=Yuki("I'm here."))
        root = self.d
        (root / "letters").mkdir()
        (root / "letters" / "2027-01-14T2105-lumen.json").write_text(json.dumps(
            {"from": "lumen", "at": at(21, 5, day=14), "stamp": "2027-01-14T2105", "text": "A letter."}))
        page = site.render_letters(site.transcript_items(root))
        self.assertIn("> A letter.", page)
        self.assertIn("### A conversation", page)
        self.assertIn("*Lumen started it.*", page)
        self.assertIn("> I'm here.", page)
        self.assertLess(page.index("The quiet again."), page.index("A letter."))  # newest first


    def test_yuki_tells_lumen_about_the_gift(self):
        # before the gift lands, Lumen knows nothing of a wallet
        self.assertFalse(any("wallet" in l for l in talk.opening_context(self.d)))
        (self.d / "wallet.json").write_text(json.dumps(
            {"balance_ada": 50.0, "seed_ada": 50.0, "earned_ada": 0.0, "gift_arrived_at": at(11)}))
        self.assertTrue(talk.gift_pending(self.d))
        self.assertFalse(any("wallet" in l for l in talk.opening_context(self.d)))
        # off-hours knocks happen while the news waits
        self.assertTrue(talk.knock_due(self.d, at(12, 5)))
        # Yuki is told quietly; she's mid-call and says nothing: still pending, try again in an hour
        quiet = Yuki("nothing")
        self.assertIsNone(talk.knock(self.d, at(12, 5), quiet))
        self.assertIn("50 ADA gift has just landed", quiet.heard[0])
        self.assertTrue(talk.gift_pending(self.d))
        self.assertFalse(talk.knock_due(self.d, at(12, 40)))
        self.assertTrue(talk.knock_due(self.d, at(13, 10)))
        # next knock she tells Lumen; after that talk Lumen knows
        tells = Yuki(lambda text: "Lumen, Mick gave you something." if "landed" in text else "It's yours.")
        out = talk.maybe(self.d, at(13, 10), client=Lumen([("What?", False, ""), ("Hm. Mine.", True, "a wallet")]),
                         yuki_ask=tells, rng=lambda: 0.99)
        self.assertTrue(out["talked"])
        self.assertFalse(talk.gift_pending(self.d))
        self.assertTrue(any("wallet of your own" in l and "50 ADA" in l for l in talk.opening_context(self.d)))
        # Lumen never sent Yuki the note herself
        self.assertEqual(sum("landed" in h for h in tells.heard), 1)

    def test_lumen_opening_carries_the_note_to_yuki(self):
        (self.d / "wallet.json").write_text(json.dumps(
            {"balance_ada": 50.0, "seed_ada": 50.0, "earned_ada": 0.0, "gift_arrived_at": at(11)}))
        yuki = Yuki()
        self.run_talk([("The quiet again.", False, ""), ("Bye.", True, "x")], yuki=yuki)
        self.assertTrue(yuki.heard[0].startswith("(A quiet note for you, Yuki"))
        self.assertNotIn("landed", yuki.heard[1])
        self.assertFalse(talk.gift_pending(self.d))

    def test_yuki_tells_lumen_about_her_face(self):
        from lumen import nft
        self.assertFalse(any("face" in l for l in talk.opening_context(self.d)))
        nft.tell(out=lambda *_: None, now=lambda: at(10), root=self.d)
        self.assertTrue(talk.face_pending(self.d))
        self.assertFalse(any("face" in l for l in talk.opening_context(self.d)))
        yuki = Yuki()
        self.run_talk([("The quiet again.", False, ""), ("Bye.", True, "x")], yuki=yuki)
        self.assertIn("she has a face now", yuki.heard[0])
        self.assertNotIn("face", yuki.heard[1])
        self.assertFalse(talk.face_pending(self.d))
        self.assertTrue(any("getting a face" in l for l in talk.opening_context(self.d)))
        # once minted, she sees her rings and that a secret is sealed
        d = nft.state_dir("mainnet", self.d)
        d.mkdir(parents=True)
        (d / "face.json").write_text(json.dumps({"minted_tx": "t", "layers": [{"name": "the kettle week"}]}))
        line = next(l for l in talk.opening_context(self.d) if "You have a face" in l)
        self.assertIn("\"the kettle week\"", line)
        self.assertIn("emotional maturity is 1", line)
        self.assertIn("sealed one secret", line)
        # a week she offers reaches Yuki once, in a knock
        (d / "offer.json").write_text(json.dumps({"layer": {"name": "grey tide"}, "why": "it held."}))
        quiet = Yuki("nothing")
        talk.knock(self.d, at(15), quiet)
        self.assertIn("\"grey tide\"", quiet.heard[0])
        talk.knock(self.d, at(19), quiet)
        self.assertNotIn("grey tide", quiet.heard[1])
        self.assertTrue(any("offered \"grey tide\"" in l for l in talk.opening_context(self.d)))

    def test_no_face_offers_before_she_knows(self):
        from lumen import nft
        d = nft.state_dir("mainnet", self.d)
        d.mkdir(parents=True)
        (d / "face.json").write_text(json.dumps({"minted_tx": "t", "layers": []}))
        out = []
        nft.offer("mainnet", out=out.append, root=self.d, decide=lambda s, k: self.fail("must not ask her"))
        self.assertIn("hasn't told", out[0])

    def test_choosing_a_pool_together(self):
        from lumen import stake
        (self.d / "wallet.json").write_text(json.dumps({"balance_ada": 50.0, "seed_ada": 50.0, "earned_ada": 0.0,
                                                       "gift_arrived_at": at(9)}))
        (self.d / "wallet-news.json").write_text(json.dumps({"told_at": at(10)}))
        (self.d / "stake.json").write_text(json.dumps({"status": "choosing", "opened_at": at(10), "shortlist": [
            {"pool": "poolA", "ticker": "MOTH", "name": "Moth", "says": "", "margin_pct": 1.0, "fixed_cost_ada": 170,
             "saturation_pct": 20.0, "delegators": 300, "blocks_last_3_epochs": 12, "yearly_return_pct": 2.0},
            {"pool": "poolB", "ticker": "TIDE", "name": "Tide", "says": "", "margin_pct": 0.0, "fixed_cost_ada": 170,
             "saturation_pct": 40.0, "delegators": 900, "blocks_last_3_epochs": 30, "yearly_return_pct": 1.8}]}))
        self.assertTrue(talk.choosing(self.d))
        self.assertTrue(any("[MOTH]" in l for l in talk.opening_context(self.d)))
        lumen = Lumen([("Moth or Tide?", False, ""), ("Fine. Moth.", False, ""), ("Bye.", True, "we chose Moth")])
        picks = iter(["", "MOTH", ""])
        orig = lumen.create

        schemas = []

        def create(**kw):
            schemas.append("pool" in kw["output_config"]["format"]["schema"]["properties"])
            resp = orig(**kw)
            data = json.loads(resp.content[0].text)
            data["pool"] = next(picks)
            resp.content[0].text = json.dumps(data)
            return resp
        lumen.create = create
        yuki = Yuki("Moth. Obviously.")
        t = talk.converse(self.d, at(12), "you miss Yuki", client=lumen, yuki_ask=yuki, clock=lambda: at(12))
        self.assertEqual(t.get("pool_chosen"), "MOTH")
        self.assertEqual(schemas, [True, True, False])  # once chosen, the question is closed
        self.assertIn("choose her stake pool together", yuki.heard[0])
        st = stake.state(self.d)
        self.assertEqual(st["status"], "chosen")
        self.assertEqual(st["choice"]["ticker"], "MOTH")
        self.assertFalse(talk.choosing(self.d))
        self.assertTrue(any("chose the pool [MOTH]" in l for l in talk.opening_context(self.d)))


if __name__ == "__main__":
    unittest.main()
