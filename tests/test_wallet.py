import io
import os
import stat
import tempfile
import unittest
from pathlib import Path

try:
    import pycardano  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

from lumen import wallet


@unittest.skipUnless(HAVE, "pycardano not installed")
class WalletTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name) / "wallet"

    def tearDown(self):
        self.tmp.cleanup()

    def test_standard_derivation(self):
        # pycardano's documented vector: same words give the same keys as ordinary wallet apps
        pay, _, addr = wallet.derive("test walk nut penalty hip pave soap entry language right filter choice")
        self.assertEqual(pay.to_verification_key().payload[:32].hex(),
                         "73fea80d424276ad0978d4fe5310e8bc2d485f5f6bb3bf87612989f112ad5a7d")
        self.assertTrue(addr.startswith("addr1qx2fxv2umyhttkxyxp8x0dlpdt3k6cwng5pxj3jhsydzer3"))

    def test_create_once_private_no_words_saved(self):
        out = io.StringIO()
        addr = wallet.create(self.d, out=out)
        self.assertTrue(addr.startswith("addr1q"))
        self.assertEqual(wallet.address(self.d), addr)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(stat.S_IMODE(os.stat(self.d).st_mode), 0o700)
        for f in self.d.iterdir():
            self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in self.d.iterdir()),
                         ["address", "payment.skey", "payment.vkey", "stake.skey", "stake.vkey"])
        with self.assertRaises(SystemExit):
            wallet.create(self.d)
        self.assertEqual(wallet.address(self.d), addr)

    def test_words_need_a_real_terminal(self):
        with self.assertRaises(SystemExit):
            wallet.create(self.d, show_words=True, out=io.StringIO())
        self.assertFalse(self.d.exists())


if __name__ == "__main__":
    unittest.main()
