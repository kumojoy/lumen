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


if __name__ == "__main__":
    unittest.main()
