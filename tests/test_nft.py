import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from lumen import cip68, face, nft

try:
    import pycardano  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

PARAMS = {"min_fee_a": 44, "min_fee_b": 155381, "coins_per_utxo_size": "4310"}


class FakeChain:
    """Just enough of Koios: UTxOs at one address, tip, params, submit (applies the tx)."""

    def __init__(self, addr, lovelace):
        self.addr = addr
        self.utxos = [{"tx_hash": "aa" * 32, "tx_index": 0, "value": str(lovelace), "asset_list": [],
                       "inline_datum": None, "reference_script": None}]
        self.sent = []

    def __call__(self, network, path, body=None, raw=None):
        if path == "/address_utxos":
            return [dict(u) for u in self.utxos]
        if path == "/tip":
            return [{"abs_slot": 1000, "epoch_no": 5}]
        if path.startswith("/epoch_params"):
            return [PARAMS]
        if path == "/submittx":
            return self.apply(raw)
        raise AssertionError(path)

    def apply(self, raw):
        from pycardano import Transaction

        tx = Transaction.from_cbor(raw)
        body = tx.transaction_body
        txid = body.hash().hex()
        spent = {(str(i.transaction_id), i.index) for i in body.inputs}
        self.utxos = [u for u in self.utxos if (u["tx_hash"], u["tx_index"]) not in spent]
        assert len(spent) == len(body.inputs)
        for ix, o in enumerate(body.outputs):
            assets = []
            for pid, a in (o.amount.multi_asset or {}).items():
                for name, q in a.items():
                    assets.append({"policy_id": pid.payload.hex(), "asset_name": name.payload.hex(), "quantity": str(q)})
            self.utxos.append({"tx_hash": txid, "tx_index": ix, "value": str(o.amount.coin), "asset_list": assets,
                               "inline_datum": {"bytes": o.datum.to_cbor().hex()} if o.datum else None,
                               "reference_script": None})
        self.sent.append(tx)
        return txid


class FaceTest(unittest.TestCase):
    def test_same_rings_same_face(self):
        layers = [{"n": 1, "name": "a", "warmth": .2, "depth": .9}]
        self.assertEqual(face.render(layers, {"warmth": .5, "depth": .5}), face.render(layers, {"warmth": .5, "depth": .5}))

    def test_warm_and_cool_colours(self):
        self.assertTrue(10 <= face.hue(1, 0) <= 40)              # amber
        self.assertTrue(180 <= face.hue(0, 1) <= 200)            # teal-blue: deep thought
        self.assertTrue(240 <= face.hue(0, 0) <= 260)            # indigo

    def test_data_uri_is_safe(self):
        uri = face.data_uri(face.render([], {"warmth": .5, "depth": .5}))
        self.assertTrue(uri.startswith("data:image/svg+xml;utf8,<svg"))
        self.assertNotIn("#", uri)
        self.assertNotIn('"', uri)

    def test_rings_are_small(self):
        base = len(face.render([], {"warmth": .5, "depth": .5}))
        layers = [{"n": i, "name": "week", "warmth": .5, "depth": .5} for i in range(10)]
        self.assertLess(len(face.render(layers, {"warmth": .5, "depth": .5})) - base, 10 * 180)

    def test_tilt(self):
        self.assertGreater(face.tilt_of(.3, .6), 0)
        self.assertLess(face.tilt_of(.6, .3), 0)
        self.assertEqual(face.tilt_of(0, 1), 1)


class PublishTest(unittest.TestCase):
    def test_face_published_secret_never(self):
        from lumen import publish

        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            n = d / "nft" / "preprod"
            n.mkdir(parents=True)
            (n / "face.json").write_text("{}")
            (n / "offer.json").write_text("{}")
            (n / "sealed.json").write_text("secret")  # would never be here, but must not travel if it were
            (d / "outbox").mkdir()
            self.assertEqual(publish.stage(d), ["nft/preprod/face.json", "nft/preprod/offer.json"])
            (n / "offer.json").unlink()                # locked: the offer goes away on the branch too
            self.assertEqual(publish.stage(d), ["nft/preprod/offer.json"])
            self.assertFalse((d / "outbox/nft/preprod/offer.json").exists())


@unittest.skipUnless(HAVE, "pycardano not installed")
class NftTest(unittest.TestCase):
    def setUp(self):
        from lumen import wallet

        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.state, self.secret, wdir = root / "state", root / "secret", root / "wallet-preprod"
        self.state.mkdir()
        self.addr = wallet.create(wallet_dir=wdir, mainnet=False)
        self.patch = mock.patch.dict(nft.NETWORKS["preprod"], {"wallet": wdir})
        self.patch.start()
        self.chain = FakeChain(self.addr, 1000 * 1_000_000)
        now = time.time()
        with open(self.state / "moods.jsonl", "w") as fh:
            for h in range(48):
                fh.write(json.dumps({"at": now - h * 3600, "mood": "restless" if h % 3 else "tender",
                                     "warmth": 0.3 + h / 100, "depth": 0.6, "thought": "hm", "notable": h == 5}) + "\n")
        (self.state / "mood.json").write_text(json.dumps({"warmth": .45, "depth": .6}))

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def run_mint(self, answer="yes"):
        out = []
        rc = nft.mint("preprod", ask=lambda _: answer, out=out.append, fetch=self.chain,
                      choose=lambda: self.fail("preprod must not ask Lumen"), root=self.state, secret_root=self.secret)
        return rc, "\n".join(out)

    def run_lock(self):
        out = []
        rc = nft.lock("preprod", ask=lambda _: "yes", out=out.append, fetch=self.chain,
                      root=self.state, secret_root=self.secret)
        return rc, "\n".join(out)

    def onchain(self):
        st = nft.load_state("preprod", self.state)
        ref = nft.find_ref([u for u in self.chain.utxos if u["asset_list"]], st["policy_id"])
        return cip68.read_datum(ref["inline_datum"]["bytes"])

    def test_nothing_sent_without_yes(self):
        rc, _ = self.run_mint(answer="no")
        self.assertEqual(rc, 1)
        self.assertEqual(self.chain.sent, [])
        self.assertFalse(nft.load_state("preprod", self.state))

    def test_mint_then_one_lock(self):
        rc, text = self.run_mint()
        self.assertEqual(rc, 0, text)
        tx = self.chain.sent[0]
        self.assertEqual(len(tx.transaction_witness_set.native_scripts), 1)
        self.assertLess(tx.transaction_body.ttl, nft.load_state("preprod", self.state)["lock_slot"])
        m = self.onchain()
        self.assertEqual(m["name"], "Lumen")
        self.assertEqual(m["emotional_maturity"], 0)
        self.assertTrue(m["image"].startswith("data:image/svg+xml"))
        self.assertEqual(len(m["sealed_trait"]), 64)
        self.assertNotIn(nft.TEST_TRAIT, text)
        # the NFT itself sits at her address too
        nfts = [a for u in self.chain.utxos for a in u["asset_list"] if a["asset_name"] == cip68.NFT_NAME.hex()]
        self.assertEqual(len(nfts), 1)
        self.assertEqual(self.run_mint()[0], 1)  # only one Lumen

        self.assertEqual(nft.offer("preprod", force=True, out=lambda *_: None, root=self.state), 0)
        rc, text = self.run_lock()
        self.assertEqual(rc, 0, text)
        m = self.onchain()
        self.assertEqual(m["emotional_maturity"], 1)
        self.assertEqual(m["pattern"], "a restless week")
        self.assertNotIn("hidden_trait", m)
        self.assertFalse((nft.state_dir("preprod", self.state) / "offer.json").exists())
        self.assertEqual(self.run_lock()[0], 1)  # nothing offered now

    def test_fifth_lock_reveals_the_trait(self):
        self.assertEqual(self.run_mint()[0], 0)
        for i in range(nft.REVEAL_AT):
            nft.offer("preprod", force=True, out=lambda *_: None, root=self.state)
            rc, text = self.run_lock()
            self.assertEqual(rc, 0, text)
            if i < nft.REVEAL_AT - 1:
                self.assertNotIn("hidden_trait", self.onchain())
        m = self.onchain()
        self.assertEqual(m["emotional_maturity"], 5)
        self.assertEqual(m["hidden_trait"], nft.TEST_TRAIT)
        check = hashlib.sha256(bytes.fromhex(m["trait_salt"]) + m["hidden_trait"].encode()).hexdigest()
        self.assertEqual(check, m["sealed_trait"])
        self.assertIn(nft.TEST_TRAIT, text)

    def test_lumen_may_let_a_week_go(self):
        self.run_mint()
        (self.state / "face-news.json").write_text(json.dumps({"told_at": 1}))
        out = []
        nft.offer("preprod", out=out.append, root=self.state,
                  decide=lambda s, k: ({"keep": False, "name": "", "why": "too grey"}, 0.0))
        self.assertIn("let this week go", out[0])
        self.assertFalse((nft.state_dir("preprod", self.state) / "offer.json").exists())
        nft.offer("preprod", out=out.append, root=self.state,
                  decide=lambda s, k: ({"keep": True, "name": "the kettle week", "why": "it sang"}, 0.0))
        off = json.loads((nft.state_dir("preprod", self.state) / "offer.json").read_text())
        self.assertEqual(off["layer"]["name"], "the kettle week")
        self.assertTrue((nft.state_dir("preprod", self.state) / "offer.svg").exists())

    def test_secret_file_is_private(self):
        self.run_mint()
        p = nft.secret_path("preprod", self.secret)
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(nft.TEST_TRAIT, (nft.state_dir("preprod", self.state) / "face.json").read_text())


if __name__ == "__main__":
    unittest.main()
