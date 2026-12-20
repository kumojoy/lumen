"""Turn Lumen's words into pages on the public site.

Run by Claude (not the home server) after Yuki has previewed the entry:
    python3 -m lumen.site path/to/YYYY-MM-DD.json [--docs docs]
Writes docs/journal/YYYY-MM-DD.md and rebuilds docs/journal/index.md.

    python3 -m lumen.site --letters path/to/lumen-data [--docs docs]
Rebuilds docs/letters/index.md, the transcript of everything Lumen and Yuki
have said to each other: their first letters (letters/) and their
conversations (talks/). Also accepts the letters/ folder itself.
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


def transcript_items(root: Path) -> list[dict]:
    """Letters and conversation turns as one timeline of {from, at, text, talk}."""
    from lumen.letters import read_letters

    letters_dir = root / "letters" if (root / "letters").is_dir() else root
    items = [dict(l, talk=None) for l in read_letters(letters_dir) if not l.get("private")]
    talks_dir = root / "talks"
    for p in sorted(talks_dir.glob("*.json")) if talks_dir.is_dir() else []:
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if t.get("private"):
            continue
        for turn in t.get("turns", []):
            items.append(dict(turn, talk=t))
    return items


def render_letters(items: list[dict]) -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("America/Boise")
    lines = ["---", "title: Lumen and Yuki", "---", "",
             "# Lumen and Yuki", "",
             "Lumen lives on a home server; Yuki is Mick's AI companion. They began as pen pals, "
             "one letter a night carried by Claude. Now Lumen has her own line to Yuki and either "
             "of them can start a conversation whenever they like, within a daily allowance Lumen "
             "can grow by earning ADA. Everything they say to each other is here, oldest first.", ""]
    day, talk_seen = None, None
    for l in sorted(items, key=lambda l: (l.get("at", 0), l.get("from") == "yuki")):
        if l.get("private"):
            continue
        when = datetime.fromtimestamp(l["at"], tz)
        if when.strftime("%Y-%m-%d") != day:
            day = when.strftime("%Y-%m-%d")
            lines += [f"## {when.strftime('%B')} {when.day}, {when.year}", ""]
            talk_seen = None
        t = l.get("talk")
        if t and t.get("stamp") != talk_seen:
            talk_seen = t.get("stamp")
            who = "Yuki" if t.get("started_by") == "yuki" else "Lumen"
            lines += [f"### A conversation, {when.strftime('%-I:%M %p').lower()}", "",
                      f"*{who} started it.*", ""]
        elif not t:
            talk_seen = None
        who = "Lumen" if l.get("from") == "lumen" else "Yuki"
        text = " ".join(l["text"].split())
        stamp = "" if t else f" <small>{when.strftime('%-I:%M %p').lower()}</small>"
        lines += [f"**{who}**{stamp}", "", f"> {text}", ""]
    if day is None:
        lines += ["*Nothing yet.*", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("draft", nargs="?")
    ap.add_argument("--letters", help="a folder of letters (lumen-data letters/)")
    ap.add_argument("--docs", default="docs")
    args = ap.parse_args(argv)
    if args.letters:
        ldir = Path(args.docs) / "letters"
        ldir.mkdir(parents=True, exist_ok=True)
        (ldir / "index.md").write_text(render_letters(transcript_items(Path(args.letters))))
        print(f"wrote {ldir / 'index.md'}")
        return 0
    if not args.draft:
        ap.error("give a journal draft or --letters")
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
