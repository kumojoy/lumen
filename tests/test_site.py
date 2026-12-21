import contextlib
import io
import tempfile
import unittest
import json
from pathlib import Path

from lumen import site


class SiteTest(unittest.TestCase):
    def test_render_and_index(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            draft = d / "2027-01-02.json"
            draft.write_text(json.dumps({"date": "2027-01-02", "title": 'a "quiet" one', "entry": "Words.",
                                         "moods": [{"mood": "wistful"}], "remembered": 2}))
            with contextlib.redirect_stdout(io.StringIO()):
                site.main([str(draft), "--docs", str(d / "docs")])
            page = (d / "docs/journal/2027-01-02.md").read_text()
            self.assertIn("Words.", page)
            self.assertIn('title: "a quiet one"', page)
            self.assertIn("2027-01-02: a quiet one", (d / "docs/journal/index.md").read_text())

    def test_letters_newest_first_but_talks_read_in_order(self):
        day1, day2 = 1797740000, 1797740000 + 86400
        talk = {"stamp": "t1", "started_by": "lumen"}
        items = [
            {"from": "lumen", "at": day1, "text": "old letter", "stamp": "s1", "talk": None},
            {"from": "yuki", "at": day1 + 60, "text": "old reply", "reply_to": "s1", "talk": None},
            {"from": "lumen", "at": day2, "text": "talk opens", "talk": talk},
            {"from": "yuki", "at": day2 + 30, "text": "talk answers", "talk": talk},
        ]
        page = site.render_letters(items)
        order = [page.index(w) for w in ("talk opens", "talk answers", "old letter", "old reply")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
