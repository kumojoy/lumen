import json
import random
import tempfile
import unittest
from pathlib import Path

from lumen import stake

try:
    import pycardano  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

POOLS = [{"pool_id_bech32": f"pool{i}", "ticker": f"P{i}", "margin": 0.01, "fixed_cost": "170000000",
          "active_stake": str(int(10e6 * 1e6)), "pool_group": None, "retiring_epoch": None} for i in range(10)]
POOLS.append({"pool_id_bech32": "poolbig", "ticker": "BIG", "margin": 0.0, "fixed_cost": "170000000",
              "active_stake": str(int(90e6 * 1e6)), "pool_group": None, "retiring_epoch": None})


def fake_fetch(path, body=None, raw=None):
    if path.startswith("/pool_list"):
        return POOLS if "offset=0" in path else []
    if path == "/pool_info":
        return [{"pool_id_bech32": pid, "pool_status": "registered", "retiring_epoch": None,
                 "live_saturation": 95.0 if pid == "pool3" else 20.0, "margin": 0.01, "fixed_cost": "170000000",
                 "live_delegators": 300, "meta_json": {"ticker": "P" + pid[4:], "name": "Pool " + pid[4:],
                                                       "description": "pick   me\nplease"}}
                for pid in body["_pool_bech32_ids"]]
    if path.startswith("/pool_history"):
        dead = "pool5" in path
        return [{"epoch_no": 675 - k, "block_cnt": 0 if dead else 4, "epoch_ros": 2.0} for k in range(4)]
    raise AssertionError(path)


class StakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_shortlist_is_healthy_and_made_once(self):
        st = stake.shortlist(self.d, 1000, fetch=fake_fetch, rng=random.Random(1))
        self.assertEqual(st["status"], "choosing")
        tickers = {p["ticker"] for p in st["shortlist"]}
        self.assertEqual(len(tickers), stake.SHORTLIST_SIZE)
        self.assertFalse(tickers & {"BIG", "P3", "P5"})  # too big, too full, not making blocks
        self.assertEqual(st["shortlist"][0]["says"], "pick me please")
        self.assertIn("[P", stake.shortlist_text(st))
        again = stake.shortlist(self.d, 2000, fetch=lambda *a, **k: self.fail("fetched again"))
        self.assertEqual(again["opened_at"], 1000)

    def test_choose_only_from_the_shortlist(self):
        st = stake.shortlist(self.d, 1000, fetch=fake_fetch, rng=random.Random(1))
        t = st["shortlist"][2]["ticker"]
        self.assertIsNone(stake.choose(self.d, "NOPE", "because", "s", 1100))
        got = stake.choose(self.d, f"[{t.lower()}]", "it felt right", "2027-01-15T1200", 1100)
        self.assertEqual(got["status"], "chosen")
        self.assertEqual(got["choice"]["ticker"], t)
        self.assertIsNone(stake.choose(self.d, t, "again", "s", 1200))  # once chosen, done

    @unittest.skipUnless(HAVE, "pycardano not installed")
    def test_delegation_transaction(self):
        from nacl.signing import VerifyKey
        from pycardano import HDWallet, Transaction

        from lumen import wallet
        pay, stk, addr = wallet.derive(HDWallet.generate_mnemonic(strength=256))
        utxos = [{"tx_hash": "ab" * 32, "tx_index": 0, "value": "50000000"}]
        params = {"min_fee_a": 44, "min_fee_b": 155381, "key_deposit": "2000000"}
        pool = "pool1z5uqdk7dzdxaae5633fqfcu2eqzy3a3rgtuvy087fdld7yws0xt"
        tx, fee, deposit, change = stake.build_delegation(utxos, addr, pay, stk, pool, False, params, 999)
        self.assertEqual(deposit, 2_000_000)
        self.assertEqual(change + fee + deposit, 50_000_000)
        t = Transaction.from_cbor(tx.to_cbor())
        self.assertGreaterEqual(fee, 44 * len(tx.to_cbor()) + 155381)
        cert = t.transaction_body.certificates[0].to_primitive()
        self.assertEqual(cert[0], 13)  # register + delegate + vote delegation
        self.assertEqual(cert[2].hex(), "153806dbcd134ddee69a8c5204e38ac80448f62342f8c23cfe4b7edf")
        self.assertEqual(cert[3], [2])  # always abstain
        self.assertEqual(cert[4], 2_000_000)
        for w in t.transaction_witness_set.vkey_witnesses:
            VerifyKey(w.vkey.payload[:32]).verify(t.transaction_body.hash(), w.signature)
        self.assertEqual(len(t.transaction_witness_set.vkey_witnesses), 2)
        tx2, fee2, dep2, _ = stake.build_delegation(utxos, addr, pay, stk, pool, True, params, 999)
        self.assertEqual(dep2, 0)
        self.assertEqual(Transaction.from_cbor(tx2.to_cbor()).transaction_body.certificates[0].to_primitive()[0], 10)


if __name__ == "__main__":
    unittest.main()
