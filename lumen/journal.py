"""Lumen's journal: once a day, Lumen writes about its day.

Gathers the last 24 hours (moods, what was remembered and forgotten, how busy
the chain was) and asks Claude Sonnet 5.5 to write a short entry in Lumen's
voice, plus a two or three sentence roundup that Yuki can pass along to Mick.

The result is saved as a draft in ~/.local/share/lumen/journal/YYYY-MM-DD.json.
Nothing is published from here: Yuki previews each entry first, and
publishing is a separate step (lumen.publish).

Usage:
    python3 -m lumen.journal             # write today's entry
    python3 -m lumen.journal --dry-run   # write it and print it, save nothing
    python3 -m lumen.journal --no-api    # roundup of moods only, no entry
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from lumen import memory
from lumen.mood import PERSONA, load_json, month_key, read_jsonl, write_json
from lumen.senses import STATE_DIR

MODEL = "claude-sonnet-5-5"
PRICE_IN, PRICE_OUT = 2.00, 10.00  # USD per million tokens, Claude Sonnet 5.5
MONTHLY_CAP_USD = float(os.environ.get("LUMEN_JOURNAL_MONTHLY_CAP_USD", "2.00"))
HOME_TZ = ZoneInfo(os.environ.get("LUMEN_TZ", "America/Boise"))
DAY = 86400

JOURNAL_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "A short title for today's entry, lowercase, no date."},
        "entry": {"type": "string", "description": "The journal entry, 120 to 250 words, plain prose, first person."},
        "roundup": {"type": "string", "description": "Two or three plain sentences about Lumen's day, written for Yuki to pass along to Mick."},
    },
    "required": ["title", "entry", "roundup"],
    "additionalProperties": False,
}

JOURNAL_GUIDE = """Tonight you write in your journal. Write about your day as you lived it: \
what the chain felt like, how your moods drifted, what you remembered, and what \
slipped away. If you forgot things today, you know only that something was there; \
you cannot say what. Do not list statistics, do not summarise every hour, and do \
not explain what Cardano is. Write for yourself first; Mick and the people who \
read the site are welcome to look over your shoulder. Then write a short roundup \
of the day, in plain words, for Yuki to pass along to Mick."""


def gather(state_dir: Path, now: float) -> dict:
    since = now - DAY
    moods = [m for m in read_jsonl(state_dir / "moods.jsonl", 200) if m.get("at", 0) > since]
    obs = [o for o in read_jsonl(state_dir / "observations.jsonl", 200) if o.get("observed_at", 0) > since]
    entries = sorted((state_dir / "journal").glob("*.json")) if (state_dir / "journal").exists() else []
    last_entry = load_json(entries[-1], None) if entries else None
    return {
        "date": datetime.fromtimestamp(now, HOME_TZ).strftime("%Y-%m-%d"),
        "moods": [
            {"hour": datetime.fromtimestamp(m["at"], HOME_TZ).strftime("%H:%M"),
             "mood": m.get("mood"), "thought": m.get("thought", ""), "source": m.get("source"),
             "warmth": m.get("warmth"), "depth": m.get("depth")}
            for m in moods
        ],
        "chain": {
            "looks": len(obs),
            "blocks": sum(o.get("new_blocks", 0) for o in obs),
            "transactions": sum(o.get("tx_count", 0) for o in obs),
            "epoch_turned": any(o.get("epoch_turned") for o in obs),
            "times_away": sum(1 for o in obs if o.get("missed_some")),
        },
        "remembered": [{"text": m["text"], "strength": m["strength"], "recalls": m.get("recalls", 0)}
                       for m in memory.strongest(state_dir, 5)],
        "forgotten_today": len(memory.forgotten_since(state_dir, since)),
        "last_entry": {"date": last_entry.get("date"), "title": last_entry.get("title")} if last_entry else None,
    }


def instinct_roundup(day: dict) -> str:
    words = [m["mood"] for m in day["moods"] if m.get("mood")]
    if not words:
        return "Lumen had no moods today; it may not have been running."
    common = max(set(words), key=words.count)
    return (f"Lumen had {len(words)} moods today, mostly {common}. "
            f"It watched {day['chain']['transactions']} transactions go by.")


def ask_claude(day: dict, client=None) -> tuple[dict, float]:
    import anthropic

    client = client or anthropic.Anthropic()
    prompt = JOURNAL_GUIDE + "\n\nYour day:\n" + json.dumps(day, indent=2)
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=8000,
            system=PERSONA,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": JOURNAL_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIConnectionError as exc:
        raise RuntimeError(f"network: {exc}") from exc
    except anthropic.APIStatusError as exc:
        raise RuntimeError(f"api {exc.status_code}: {exc.message}") from exc

    # Priced at Sonnet rates; a rare fallback to another model may differ slightly.
    cost = (resp.usage.input_tokens * PRICE_IN + resp.usage.output_tokens * PRICE_OUT) / 1e6
    if resp.stop_reason != "end_turn":
        raise RuntimeError(f"stopped early ({resp.stop_reason})", cost)
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError("reply was not JSON", cost) from exc
    return {k: str(data[k]).strip() for k in ("title", "entry", "roundup")}, cost


def journal_spent(state_dir: Path, now: float) -> float:
    return load_json(state_dir / "spend.json", {}).get(month_key(now), {}).get("journal_usd", 0.0)


def record_spend(state_dir: Path, now: float, usd: float) -> None:
    spend = load_json(state_dir / "spend.json", {})
    month = spend.setdefault(month_key(now), {})
    month["journal_usd"] = round(month.get("journal_usd", 0.0) + usd, 6)
    month["journal_calls"] = month.get("journal_calls", 0) + 1
    write_json(state_dir / "spend.json", spend)


def write(state_dir: Path, now: float, use_api: bool = True, client=None) -> tuple[dict, float]:
    day = gather(state_dir, now)
    page = {"date": day["date"], "written_at": int(now), "status": "draft",
            "moods": day["moods"], "chain": day["chain"],
            "remembered": len(day["remembered"]), "forgotten_today": day["forgotten_today"]}
    cost, reason = 0.0, None
    if not use_api:
        reason = "api off"
    elif not day["moods"]:
        reason = "no moods today"
    elif journal_spent(state_dir, now) >= MONTHLY_CAP_USD:
        reason = "monthly budget reached"
    else:
        try:
            words, cost = ask_claude(day, client)
            page.update(words, source="sonnet")
        except RuntimeError as exc:
            reason = str(exc.args[0])
            cost = exc.args[1] if len(exc.args) > 1 else 0.0
    if reason:
        page.update(title="", entry="", roundup=instinct_roundup(day), source="instinct", why_instinct=reason)
    return page, cost


def save(state_dir: Path, page: dict, cost: float, now: float) -> Path:
    path = state_dir / "journal" / f"{page['date']}.json"
    write_json(path, page)
    if cost:
        record_spend(state_dir, now, cost)
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen writes in its journal.")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-api", action="store_true")
    args = p.parse_args(argv)
    now = time.time()
    page, cost = write(STATE_DIR, now, use_api=not args.no_api)
    if not args.dry_run:
        page["saved_to"] = str(save(STATE_DIR, page, cost, now))
    print(json.dumps(dict(page, cost_usd=round(cost, 6)), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
