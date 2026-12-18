import json
import tempfile
import unittest
from pathlib import Path

from lumen import memory

DAY = 86400


def mood(notable=True, thought="The chain went quiet and I listened.", **feel):
    f = {"energy": 0.5, "unease": 0.4, "curiosity": 0.1}
    f.update(feel)
    return {"mood": "wistful", "thought": thought, "notable": notable, "feelings": f}


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_notable_mood_becomes_memory(self):
        s = memory.tend(self.d, mood(), [], now=0)
        self.assertEqual(s["formed"], ["The chain went quiet and I listened."])
        self.assertEqual(memory.load(self.d)[0]["strength"], 1.0)

    def test_ordinary_mood_is_not_kept(self):
        memory.tend(self.d, mood(notable=False), [], now=0)
        self.assertEqual(memory.load(self.d), [])

    def test_epoch_turn_is_remembered(self):
        s = memory.tend(self.d, mood(notable=False), [{"epoch_turned": True, "tip_epoch": 333}], now=0)
        self.assertIn("Epoch 333", s["formed"][0])

    def test_fades_by_half_every_three_days(self):
        memory.tend(self.d, mood(), [], now=0)
        memory.tend(self.d, mood(notable=False, energy=0.95, unease=0.0, curiosity=0.9), [], now=3 * DAY)
        self.assertAlmostEqual(memory.load(self.d)[0]["strength"], 0.5, places=3)

    def test_similar_feeling_recalls_and_strengthens(self):
        memory.tend(self.d, mood(), [], now=0)
        s = memory.tend(self.d, mood(notable=False), [], now=3 * DAY)
        self.assertEqual(len(s["recalled"]), 1)
        m = memory.load(self.d)[0]
        self.assertAlmostEqual(m["strength"], 0.8, places=3)
        self.assertEqual(m["recalls"], 1)

    def test_faded_memory_is_forgotten_and_its_words_erased(self):
        memory.tend(self.d, mood(thought="a secret about the quiet"), [], now=0)
        far = dict(energy=0.95, unease=0.0, curiosity=0.9)
        s = memory.tend(self.d, mood(notable=False, **far), [], now=12 * DAY)  # 1/16 strength
        self.assertEqual(s["forgotten"], 1)
        self.assertEqual(memory.load(self.d), [])
        traces = (self.d / "forgotten.jsonl").read_text()
        self.assertNotIn("secret", traces)
        self.assertEqual(json.loads(traces)["was_a"], "wistful")
        self.assertEqual(len(memory.forgotten_since(self.d, 11 * DAY)), 1)

    def test_crowding_keeps_strongest(self):
        for i in range(memory.MAX_MEMORIES + 3):
            memory.tend(self.d, mood(thought=f"t{i}", energy=(i % 10) / 10), [], now=i)
        self.assertEqual(len(memory.load(self.d)), memory.MAX_MEMORIES)


if __name__ == "__main__":
    unittest.main()
