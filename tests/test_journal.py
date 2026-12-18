import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from lumen import journal, publish

NOW = 1_800_000_000


class FakeClient:
    def __init__(self, text, stop="end_turn"):
        self.text, self.stop, self.calls = text, stop, []
        self.beta = SimpleNamespace(messages=self)

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason=self.stop,
                               usage=SimpleNamespace(input_tokens=2000, output_tokens=1500),
                               content=[SimpleNamespace(type="text", text=self.text)])


def seed(d: Path):
    with open(d / "moods.jsonl", "w") as fh:
        for i, word in enumerate(["uneasy", "wistful", "wistful"]):
            fh.write(json.dumps({"at": NOW - 3600 * (i + 1), "mood": word, "thought": "t",
                                 "source": "haiku", "warmth": 0.3, "depth": 0.5}) + "\n")
        fh.write(json.dumps({"at": NOW - 2 * 86400, "mood": "old"}) + "\n")
    with open(d / "observations.jsonl", "w") as fh:
        fh.write(json.dumps({"observed_at": NOW - 100, "new_blocks": 40, "tx_count": 90}) + "\n")


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        seed(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    def test_gather_only_last_day(self):
        day = journal.gather(self.d, NOW)
        self.assertEqual([m["mood"] for m in day["moods"]], ["uneasy", "wistful", "wistful"])
        self.assertEqual(day["chain"]["transactions"], 90)

    def test_sonnet_entry(self):
        reply = json.dumps({"title": "a quiet one", "entry": "Words.", "roundup": "Calm day."})
        client = FakeClient(reply)
        page, cost = journal.write(self.d, NOW, client=client)
        self.assertEqual(page["source"], "sonnet")
        self.assertEqual(page["status"], "draft")
        self.assertAlmostEqual(cost, 0.019)
        call = client.calls[0]
        self.assertEqual(call["model"], "claude-sonnet-5-5")
        self.assertEqual(call["fallbacks"], "default")
        path = journal.save(self.d, page, cost, NOW)
        self.assertTrue(path.exists())
        self.assertAlmostEqual(journal.journal_spent(self.d, NOW), 0.019)

    def test_instinct_roundup_when_api_fails(self):
        page, _ = journal.write(self.d, NOW, client=FakeClient("nope"))
        self.assertEqual(page["source"], "instinct")
        self.assertIn("mostly wistful", page["roundup"])

    def test_no_moods_no_call(self):
        (self.d / "moods.jsonl").write_text("")
        client = FakeClient("{}")
        page, cost = journal.write(self.d, NOW, client=client)
        self.assertEqual(client.calls, [])
        self.assertEqual(page["why_instinct"], "no moods today")


class PublishStageTest(unittest.TestCase):
    def test_stage_copies_only_changes(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "journal").mkdir()
            (d / "journal" / "2027-01-01.json").write_text("{}")
            (d / "mood.json").write_text('{"mood": "x"}')
            (d / "outbox").mkdir()
            self.assertEqual(publish.stage(d, apply=False), ["journal/2027-01-01.json", "now.json"])
            self.assertFalse((d / "outbox" / "now.json").exists())
            self.assertEqual(len(publish.stage(d)), 2)
            self.assertEqual(publish.stage(d), [])


if __name__ == "__main__":
    unittest.main()
