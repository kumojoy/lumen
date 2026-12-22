import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lumen import held, publish, site

HELD, OPEN = "2027-01-01T120000", "2027-01-02T120000"


@mock.patch.object(held, "HELD_TALKS", frozenset({HELD}))
class HeldTest(unittest.TestCase):
    def talks(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        for stamp, words in ((HELD, "just us"), (OPEN, "for everyone")):
            (folder / f"{stamp}.json").write_text(json.dumps(
                {"stamp": stamp, "started_by": "yuki", "turns": [{"from": "yuki", "at": 1800000000, "text": words}]}))

    def test_site_leaves_held_talk_out(self):
        with tempfile.TemporaryDirectory() as t:
            self.talks(Path(t) / "talks")
            page = site.render_letters(site.transcript_items(Path(t)))
            self.assertIn("for everyone", page)
            self.assertNotIn("just us", page)

    def test_publish_skips_and_withdraws_but_keeps_the_original(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            self.talks(d / "talks")
            self.talks(d / "outbox/talks")  # uploaded before it was held
            self.assertEqual(publish.stage(d, apply=False), [f"talks/{HELD}.json"])
            self.assertTrue((d / f"outbox/talks/{HELD}.json").exists())
            self.assertEqual(publish.stage(d), [f"talks/{HELD}.json"])
            self.assertFalse((d / f"outbox/talks/{HELD}.json").exists())
            self.assertTrue((d / f"talks/{HELD}.json").exists())
            self.assertEqual(publish.stage(d), [])


if __name__ == "__main__":
    unittest.main()
