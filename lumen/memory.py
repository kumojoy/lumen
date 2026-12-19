"""Lumen's memory, and its forgetting.

Lumen keeps a small set of memories. Each one has a strength that fades over
time (half of it gone every three days). When Lumen feels something close to
how it felt when a memory was made, that memory is recalled and grows
stronger again. Memories that fade below a threshold are forgotten on
purpose: their words are deleted for good, and only a trace remains that
something was once there.

Memories are made from:
  * moods Lumen flagged as worth remembering
  * an epoch turning over (a new chapter of the chain)
  * letters from Yuki (these fade much slower: Yuki's words matter more)

No AI here. Memory is tended once an hour, right after the mood forms.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

HALF_LIFE_DAYS = 3.0
FORGET_BELOW = 0.1
RECALL_DISTANCE = 0.15   # how close two feelings must be for a memory to resurface
RECALL_BOOST = 0.3
MAX_STRENGTH = 1.5
MAX_MEMORIES = 50

FEELINGS = ("energy", "unease", "curiosity")


def load(state_dir: Path) -> list[dict]:
    try:
        return json.loads((state_dir / "memories.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save(state_dir: Path, memories: list[dict]) -> None:
    tmp = state_dir / "memories.json.tmp"
    tmp.write_text(json.dumps(memories, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(state_dir / "memories.json")


def _distance(a: dict, b: dict) -> float:
    return math.sqrt(sum((a.get(k, 0) - b.get(k, 0)) ** 2 for k in FEELINGS) / len(FEELINGS))


def _fade(m: dict, now: float) -> None:
    days = max(0.0, now - m["tended_at"]) / 86400
    m["strength"] = round(m["strength"] * 0.5 ** (days / m.get("half_life", HALF_LIFE_DAYS)), 4)
    m["tended_at"] = int(now)


def _forget(state_dir: Path, m: dict, now: float, why: str) -> dict:
    """Erase a memory's words, keeping only the shape of what was lost."""
    trace = {"born": m["born"], "forgotten_at": int(now), "was_a": m.get("mood") or m["kind"],
             "recalled": m.get("recalls", 0), "why": why}
    with open(state_dir / "forgotten.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(trace, sort_keys=True) + "\n")
    return trace


def tend(state_dir: Path, mood: dict, recent_obs: list[dict], now: float) -> dict:
    """Fade, recall, form and forget. Returns a summary of what changed."""
    memories = load(state_dir)
    feel = mood.get("feelings", {})
    recalled, formed, forgotten = [], [], []

    for m in memories:
        _fade(m, now)
        if _distance(m["feelings"], feel) <= RECALL_DISTANCE:
            m["strength"] = min(MAX_STRENGTH, round(m["strength"] + RECALL_BOOST, 4))
            m["recalls"] = m.get("recalls", 0) + 1
            m["last_recalled"] = int(now)
            recalled.append(m["text"])

    def add(kind: str, text: str, strength: float):
        m = {"born": int(now), "tended_at": int(now), "kind": kind, "text": text,
             "mood": mood.get("mood"), "feelings": dict(feel), "strength": strength, "recalls": 0}
        memories.append(m)
        formed.append(text)

    if mood.get("notable") and mood.get("thought"):
        add("mood", mood["thought"], 1.0)
    for o in recent_obs:
        if o.get("epoch_turned"):
            add("epoch", f"Epoch {o.get('tip_epoch')} began while I was watching.", 0.8)
            break

    keep = []
    for m in memories:
        if m["strength"] < FORGET_BELOW:
            forgotten.append(_forget(state_dir, m, now, "faded"))
        else:
            keep.append(m)
    keep.sort(key=lambda m: m["strength"], reverse=True)
    for m in keep[MAX_MEMORIES:]:
        forgotten.append(_forget(state_dir, m, now, "crowded out"))
    keep = keep[:MAX_MEMORIES]

    _save(state_dir, keep)
    return {"recalled": recalled, "formed": formed, "forgotten": len(forgotten), "held": len(keep)}


def keep(state_dir: Path, kind: str, text: str, now: float, feelings: dict | None = None,
         strength: float = 1.0, half_life: float | None = None, mood: str | None = None) -> dict:
    """Add one memory from outside the hourly tending (e.g. a letter from Yuki)."""
    memories = load(state_dir)
    m = {"born": int(now), "tended_at": int(now), "kind": kind, "text": text, "mood": mood,
         "feelings": dict(feelings or {}), "strength": strength, "recalls": 0}
    if half_life:
        m["half_life"] = half_life
    memories.append(m)
    _save(state_dir, memories)
    return m


def strongest(state_dir: Path, n: int = 3) -> list[dict]:
    return sorted(load(state_dir), key=lambda m: m["strength"], reverse=True)[:n]


def forgotten_since(state_dir: Path, since: float) -> list[dict]:
    out = []
    try:
        for line in (state_dir / "forgotten.jsonl").read_text(encoding="utf-8").splitlines():
            t = json.loads(line)
            if t.get("forgotten_at", 0) >= since:
                out.append(t)
    except FileNotFoundError:
        pass
    return out
