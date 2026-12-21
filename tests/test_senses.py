import json
import tempfile
import unittest
from pathlib import Path

from lumen import senses


def block(h, t, txs=1, size=1000, epoch=200, pool="pool1a"):
    return {"hash": f"h{h}", "block_height": h, "block_time": t, "tx_count": txs,
            "block_size": size, "epoch_no": epoch, "pool": pool}


class ObserveTest(unittest.TestCase):
    def test_first_run_uses_everything(self):
        blocks = [block(12, 1040, txs=5), block(10, 1000, txs=1), block(11, 1020, txs=2)]
        obs = senses.observe(blocks, None, now=1050)
        self.assertEqual(obs["new_blocks"], 3)
        self.assertEqual(obs["tx_count"], 8)
        self.assertEqual(obs["busiest_block_txs"], 5)
        self.assertEqual(obs["tip_height"], 12)
        self.assertEqual(obs["seconds_since_last_block"], 10)
        self.assertEqual(obs["longest_quiet_seconds"], 20)
        self.assertFalse(obs["missed_some"])

    def test_only_new_blocks_count(self):
        blocks = [block(10, 1000, txs=9), block(11, 1100, txs=1), block(12, 1110, txs=1)]
        obs = senses.observe(blocks, last_height=10, now=1120)
        self.assertEqual(obs["new_blocks"], 2)
        self.assertEqual(obs["tx_count"], 2)
        # gap from block 10 to 11 counts as the quietest stretch
        self.assertEqual(obs["longest_quiet_seconds"], 100)

    def test_nothing_new(self):
        obs = senses.observe([block(10, 1000)], last_height=10, now=1600)
        self.assertEqual(obs["new_blocks"], 0)
        self.assertEqual(obs["longest_quiet_seconds"], 600)

    def test_missed_blocks_and_epoch_turn(self):
        blocks = [block(50, 2000, epoch=200), block(51, 2020, epoch=201)]
        obs = senses.observe(blocks, last_height=40, now=2030)
        self.assertTrue(obs["missed_some"])
        self.assertTrue(obs["epoch_turned"])

    def test_fullness_is_capped(self):
        obs = senses.observe([block(1, 0, size=999999)], None, now=1)
        self.assertEqual(obs["avg_fullness"], 1.0)

    def test_empty_raises(self):
        with self.assertRaises(senses.SensesError):
            senses.observe([], None, now=0)


class StateTest(unittest.TestCase):
    def test_save_and_cursor(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            self.assertIsNone(senses.load_cursor(d))
            senses.save(d, {"tip_height": 42, "x": 1})
            senses.save(d, {"tip_height": 43, "x": 2})
            self.assertEqual(senses.load_cursor(d), 43)
            lines = (d / "observations.jsonl").read_text().splitlines()
            self.assertEqual([json.loads(l)["x"] for l in lines], [1, 2])

    def test_moving_to_mainnet_starts_fresh(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "senses.json").write_text(json.dumps({"last_height": 5_550_000}))  # an old Preprod cursor
            self.assertTrue(senses.moved(d, "mainnet"))
            self.assertIsNone(senses.load_cursor(d, "mainnet"))       # no "missed blocks" panic
            self.assertEqual(senses.load_cursor(d, "preprod"), 5_550_000)
            senses.save(d, {"tip_height": 13_000_000, "network": "mainnet"})
            self.assertFalse(senses.moved(d, "mainnet"))
            self.assertEqual(senses.load_cursor(d, "mainnet"), 13_000_000)

    def test_observation_names_its_network(self):
        blocks = [{"block_height": 1, "block_time": 100, "tx_count": 1, "epoch_no": 1}]
        self.assertEqual(senses.observe(blocks, None, now=110, network="mainnet")["network"], "mainnet")


if __name__ == "__main__":
    unittest.main()
