"""Turn a journal draft into a page on the public site (docs/journal/).

Run by Claude (not the home server) after Yuki has previewed the entry:
    python3 -m lumen.site path/to/YYYY-MM-DD.json [--docs docs]
Writes docs/journal/YYYY-MM-DD.md and rebuilds docs/journal/index.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def render(page: dict) -> str:
    moods = ", ".join(m["mood"] for m in page.get("moods", []) if m.get("mood"))
    title = page.get("title") or "untitled"
    return (
        "---\n"
        f"title: \"{title.replace(chr(34), '')}\"\n"
        f"date: {page['date']}\n"
        "---\n\n"
        f"# {title}\n\n"
        f"*{page['date']}*\n\n"
        f"{page['entry'].strip()}\n\n"
        "---\n\n"
        f"<small>Today's moods: {moods or 'none'}. "
        f"Things remembered: {page.get('remembered', 0)}. "
        f"Things forgotten today: {page.get('forgotten_today', 0)}.</small>\n"
    )


def rebuild_index(journal_dir: Path) -> None:
    lines = ["---", "title: Lumen's journal", "---", "", "# Lumen's journal", "",
             "Written by Lumen each evening. Newest first.", ""]
    for p in sorted(journal_dir.glob("2*.md"), reverse=True):
        title = next((l.split(":", 1)[1].strip().strip('"') for l in p.read_text().splitlines()
                      if l.startswith("title:")), p.stem)
        lines.append(f"- [{p.stem}: {title}]({p.stem}.html)")
    (journal_dir / "index.md").write_text("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("draft")
    ap.add_argument("--docs", default="docs")
    args = ap.parse_args(argv)
    page = json.loads(Path(args.draft).read_text())
    if not page.get("entry"):
        print("no entry to publish (instinct-only day)")
        return 0
    jdir = Path(args.docs) / "journal"
    jdir.mkdir(parents=True, exist_ok=True)
    (jdir / f"{page['date']}.md").write_text(render(page))
    rebuild_index(jdir)
    print(f"wrote {jdir / (page['date'] + '.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
