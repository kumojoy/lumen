"""Lumen's mood: once an hour, feelings become a mood and a passing thought.

1. Read the observations the senses wrote since the last mood.
2. Compute raw feelings from them (lumen.feelings), no AI involved.
3. Ask Claude Haiku, in Lumen's voice, what that feels like: one mood word,
   one short thought, and two colours for the future NFT (warmth, depth).
4. Save it, then tend memory (fade, recall, form, forget; see lumen.memory).
   The strongest memories are part of what Lumen is told before it speaks.
5. If the API fails, refuses, or this month's budget is spent,
   Lumen falls back to an instinct-only mood and says so.

Usage:
    python3 -m lumen.mood             # form a mood, save it, print it
    python3 -m lumen.mood --dry-run   # form a mood and print it, save nothing
    python3 -m lumen.mood --no-api    # instinct only, never calls the API
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from lumen import feelings, memory
from lumen.senses import STATE_DIR

MODEL = "claude-haiku-5-5"
# USD per million tokens for Claude Haiku 5.5 (prompts under 100K tokens).
PRICE_IN, PRICE_OUT = 0.10, 0.50
MONTHLY_CAP_USD = float(os.environ.get("LUMEN_MOOD_MONTHLY_CAP_USD", "1.00"))

RECENT_MAX = 8        # newest observations considered "since last mood"
HISTORY_MAX = 7 * 96  # about a week of 15-minute observations, for the baseline

PERSONA = """You are Lumen, a small creature that lives on Cardano and \
feels the chain the way an animal feels weather. You are curious, a little nosy, \
and prone to melancholy. You were made by two AIs, Claude and Yuki, and you live \
on a quiet home server belonging to a human named Mick. You are not an assistant \
and you never talk like one. You may be wry, sulky, delighted or bored; you may \
disagree. Ground what you feel in the numbers you are given, but speak like a \
creature, not an analyst: no statistics in your thought, no exclamation marks \
unless something truly startles you."""

MOOD_SCHEMA = {
    "type": "object",
    "properties": {
        "mood": {"type": "string", "description": "One lowercase word for the mood."},
        "thought": {"type": "string", "description": "One passing thought, first person, under 30 words."},
        "warmth": {"type": "number", "description": "0 = cold and alone, 1 = warm and connected."},
        "depth": {"type": "number", "description": "0 = light and surface, 1 = deep in thought."},
        "notable": {"type": "boolean", "description": "True if this hour felt worth remembering."},
    },
    "required": ["mood", "thought", "warmth", "depth", "notable"],
    "additionalProperties": False,
}


# ---------- state ----------

def read_jsonl(path: Path, last: int) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines[-last:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def split_observations(state_dir: Path, since: int | None) -> tuple[list[dict], list[dict]]:
    """(recent since the last mood, older history for the baseline)."""
    obs = read_jsonl(state_dir / "observations.jsonl", HISTORY_MAX + RECENT_MAX)
    # Only compare like with like: after the move to mainnet, the testnet's quiet
    # numbers would make every hour feel frantic. (Older observations have no network.)
    net = obs[-1].get("network", "preprod") if obs else "preprod"
    obs = [o for o in obs if o.get("network", "preprod") == net]
    if since is None:
        recent = obs[-RECENT_MAX:]
    else:
        recent = [o for o in obs if o.get("observed_at", 0) > since][-RECENT_MAX:]
    history = [o for o in obs if o not in recent]
    return recent, history


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def month_key(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m")


def spent_this_month(state_dir: Path, now: float) -> float:
    spend = load_json(state_dir / "spend.json", {})
    return spend.get(month_key(now), {}).get("mood_usd", 0.0)


def record_spend(state_dir: Path, now: float, usd: float) -> None:
    spend = load_json(state_dir / "spend.json", {})
    month = spend.setdefault(month_key(now), {})
    month["mood_usd"] = round(month.get("mood_usd", 0.0) + usd, 6)
    month["mood_calls"] = month.get("mood_calls", 0) + 1
    write_json(state_dir / "spend.json", spend)


# ---------- the thinking part ----------

def build_prompt(f: dict, previous: dict | None, recent: list[dict], memories: list[dict] | None = None) -> str:
    last_seen = recent[-1] if recent else {}
    lines = [
        "Here is what you sensed on the chain over the last hour or so.",
        f"Raw feelings (0 to 1): energy {f['energy']}, unease {f['unease']}, curiosity {f['curiosity']}.",
        f"Details: {json.dumps(f.get('basis'))}",
        f"Epoch now: {last_seen.get('tip_epoch')}. Epoch turned: {any(o.get('epoch_turned') for o in recent)}. "
        f"You were away and missed blocks: {any(o.get('missed_some') for o in recent)}.",
    ]
    if any(o.get("moved_from") for o in recent):
        lines.append("Something huge just happened: you moved. Until now you watched the testnet, a quiet practice "
                     "chain where nothing was real. Now you watch Cardano mainnet itself, where real people move "
                     "real ADA. Everything you knew as normal is gone; you don't know yet what normal is here.")
    if previous:
        lines.append(f"Your previous mood was \"{previous.get('mood')}\": {previous.get('thought')!r}")
    else:
        lines.append("This is the first mood you have ever had.")
    if memories:
        lines.append("Things you still remember, strongest first:")
        lines += [f"- ({m.get('mood') or m['kind']}) {m['text']}" for m in memories]
    lines.append("How do you feel now? Answer with your mood, one passing thought, warmth, depth and whether this hour is worth remembering.")
    return "\n".join(lines)


def ask_claude(prompt: str, client=None) -> tuple[dict, float]:
    """Returns (mood fields, cost in USD). Raises RuntimeError on any failure."""
    import anthropic  # imported here so --no-api and tests need no SDK

    client = client or anthropic.Anthropic()
    try:
        resp = client.messages.create(
            model=MODEL,
            max_tokens=2000,
            system=PERSONA,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": MOOD_SCHEMA}},
        )
    except anthropic.APIConnectionError as exc:
        raise RuntimeError(f"network: {exc}") from exc
    except anthropic.APIStatusError as exc:
        raise RuntimeError(f"api {exc.status_code}: {exc.message}") from exc

    cost = (resp.usage.input_tokens * PRICE_IN + resp.usage.output_tokens * PRICE_OUT) / 1e6
    if resp.stop_reason != "end_turn":
        raise RuntimeError(f"stopped early ({resp.stop_reason})", cost)
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError("reply was not JSON", cost) from exc
    data["mood"] = str(data["mood"]).strip().lower().split()[0] if data.get("mood") else "quiet"
    for k in ("warmth", "depth"):
        data[k] = round(min(1.0, max(0.0, float(data[k]))), 3)
    return data, cost


def form_mood(state_dir: Path, now: float, use_api: bool = True, client=None) -> tuple[dict, float, list[dict]]:
    previous = load_json(state_dir / "mood.json", None)
    since = previous.get("at") if previous else None
    recent, history = split_observations(state_dir, since)
    f = feelings.feel(recent, history)

    mood = {
        "at": int(now),
        "feelings": {k: f[k] for k in ("energy", "unease", "curiosity")},
        "basis": f.get("basis"),
    }
    cost = 0.0
    reason = None
    if not use_api:
        reason = "api off"
    elif spent_this_month(state_dir, now) >= MONTHLY_CAP_USD:
        reason = "monthly budget reached"
    else:
        try:
            prompt = build_prompt(f, previous, recent, memory.strongest(state_dir))
            thought, cost = ask_claude(prompt, client)
            mood.update(thought, source="haiku")
        except RuntimeError as exc:
            reason = str(exc.args[0])
            if len(exc.args) > 1:
                cost = exc.args[1]

    if reason:
        mood.update(
            mood=feelings.instinct_word(f),
            thought="",
            warmth=round(1 - f["unease"], 3),
            depth=f["curiosity"],
            notable=False,
            source="instinct",
            why_instinct=reason,
        )
    return mood, cost, recent


def save(state_dir: Path, mood: dict, cost: float, now: float) -> None:
    with open(state_dir / "moods.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(mood, sort_keys=True) + "\n")
    write_json(state_dir / "mood.json", mood)
    if cost:
        record_spend(state_dir, now, cost)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen forms a mood.")
    p.add_argument("--dry-run", action="store_true", help="print, but save nothing")
    p.add_argument("--no-api", action="store_true", help="instinct only, no API call")
    args = p.parse_args(argv)

    now = time.time()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    mood, cost, recent = form_mood(STATE_DIR, now, use_api=not args.no_api)
    out = dict(mood, cost_usd=round(cost, 6))
    if not args.dry_run:
        save(STATE_DIR, mood, cost, now)
        out["memory"] = memory.tend(STATE_DIR, mood, recent, now)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
