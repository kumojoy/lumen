import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from lumen import feelings, mood


def obs(t, txs=30, window=1800, quiet=40, missed=False, epoch_turned=False):
    return {"observed_at": t, "tx_count": txs, "window_seconds": window,
            "longest_quiet_seconds": quiet, "missed_some": missed,
            "epoch_turned": epoch_turned, "tip_epoch": 332}


class FeelingsTest(unittest.TestCase):
    def test_normal_hour_is_middling(self):
        hist = [obs(i) for i in range(20)]
        f = feelings.feel([obs(100)], hist)
        self.assertAlmostEqual(f["energy"], 0.5, places=2)
        self.assertLess(f["unease"], 0.5)
        self.assertLess(f["curiosity"], 0.1)
        self.assertEqual(feelings.instinct_word(f), "watchful")

    def test_busy_hour_is_energetic_and_curious(self):
        hist = [obs(i) for i in range(20)]
        f = feelings.feel([obs(100, txs=300)], hist)
        self.assertGreater(f["energy"], 0.85)
        self.assertGreater(f["curiosity"], 0.9)

    def test_one_long_silence_among_normal_looks_stays_calm(self):
        hist = [obs(i, quiet=60) for i in range(20)]
        recent = [obs(100, quiet=60), obs(101, quiet=60), obs(102, quiet=60), obs(103, quiet=110)]
        f = feelings.feel(recent, hist)
        self.assertLess(f["unease"], 0.4)

    def test_very_long_silence_is_unsettling(self):
        hist = [obs(i, quiet=60) for i in range(20)]
        f = feelings.feel([obs(100, quiet=60), obs(101, quiet=300)], hist)
        self.assertGreaterEqual(f["unease"], 0.6)

    def test_one_burst_does_not_make_the_hour_frantic(self):
        hist = [obs(i) for i in range(20)]
        f = feelings.feel([obs(100), obs(101), obs(102, txs=300)], hist)
        self.assertAlmostEqual(f["energy"], 0.5, places=2)

    def test_missed_blocks_cause_unease(self):
        f = feelings.feel([obs(100, missed=True)], [obs(1)])
        self.assertGreaterEqual(f["unease"], 0.7)
        self.assertEqual(feelings.instinct_word(f), "uneasy")

    def test_move_compares_like_with_like(self):
        import tempfile
        from pathlib import Path
        from lumen import mood
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with open(d / "observations.jsonl", "w") as fh:
                for i in range(20):  # old testnet looks: no network field
                    fh.write(json.dumps({"observed_at": i, "tx_count": 5, "window_seconds": 60}) + "\n")
                fh.write(json.dumps({"observed_at": 30, "tx_count": 900, "window_seconds": 60,
                                     "network": "mainnet", "moved_from": "preprod"}) + "\n")
            recent, history = mood.split_observations(d, None)
            self.assertEqual(len(recent), 1)
            self.assertEqual(history, [])
            f = feelings.feel(recent, history)
            self.assertEqual(f["curiosity"], 1.0)
            self.assertIn("you moved", mood.build_prompt(f, None, recent))

    def test_no_observations(self):
        f = feelings.feel([], [])
        self.assertEqual(f["unease"], 1.0)


class FakeClient:
    def __init__(self, text, stop="end_turn"):
        self.text, self.stop, self.calls = text, stop, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(
            stop_reason=self.stop,
            usage=SimpleNamespace(input_tokens=1000, output_tokens=400),
            content=[SimpleNamespace(type="text", text=self.text)],
        )


def seed(d: Path, n=10):
    with open(d / "observations.jsonl", "w") as fh:
        for i in range(n):
            fh.write(json.dumps(obs(1000 + i * 900)) + "\n")


class MoodTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        seed(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    def test_haiku_mood_and_spend(self):
        reply = json.dumps({"mood": "Wistful", "thought": "Hardly anyone came by.",
                            "warmth": 1.7, "depth": 0.6, "notable": False})
        client = FakeClient(reply)
        m, cost, _ = mood.form_mood(self.d, now=20000, client=client)
        self.assertEqual(m["source"], "haiku")
        self.assertEqual(m["mood"], "wistful")
        self.assertEqual(m["warmth"], 1.0)  # clamped
        self.assertAlmostEqual(cost, 0.0003)
        self.assertEqual(client.calls[0]["model"], "claude-haiku-5-5")
        mood.save(self.d, m, cost, 20000)
        self.assertAlmostEqual(mood.spent_this_month(self.d, 20000), 0.0003)
        # next mood only looks at observations after this one
        recent, _ = mood.split_observations(self.d, since=m["at"])
        self.assertEqual(recent, [])

    def test_falls_back_to_instinct_on_bad_reply(self):
        m, cost, _ = mood.form_mood(self.d, now=20000, client=FakeClient("not json"))
        self.assertEqual(m["source"], "instinct")
        self.assertIn("JSON", m["why_instinct"])
        self.assertGreater(cost, 0)  # the failed call still cost something

    def test_falls_back_on_refusal(self):
        m, _, _ = mood.form_mood(self.d, now=20000, client=FakeClient("{}", stop="refusal"))
        self.assertEqual(m["source"], "instinct")

    def test_budget_cap_skips_api(self):
        mood.record_spend(self.d, 20000, mood.MONTHLY_CAP_USD)
        client = FakeClient("{}")
        m, cost, _ = mood.form_mood(self.d, now=20000, client=client)
        self.assertEqual(m["why_instinct"], "monthly budget reached")
        self.assertEqual(client.calls, [])
        self.assertEqual(cost, 0)

    def test_no_api(self):
        m, _, _ = mood.form_mood(self.d, now=20000, use_api=False)
        self.assertEqual(m["source"], "instinct")


if __name__ == "__main__":
    unittest.main()
