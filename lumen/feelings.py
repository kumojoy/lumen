"""Lumen's instincts: raw feelings computed from what the senses noticed.

No AI here, just arithmetic. These numbers ground every mood, so Lumen's
feelings always trace back to something that really happened on the chain.
They are also Lumen's fallback when the API is unreachable or the monthly
budget is spent.

Every feeling is a number from 0 to 1:
    energy     how busy the chain is compared with what Lumen is used to
    unease     long silences, or Lumen having been away and missed things
    curiosity  something unusual: a big change from normal, or a new epoch
"""

from __future__ import annotations

import math
from statistics import median


def _rate(obs: dict) -> float | None:
    """Transactions per minute in one observation, or None if it spans no time."""
    window = obs.get("window_seconds") or 0
    if window <= 0:
        return None
    return obs.get("tx_count", 0) / (window / 60)


def _squash(x: float) -> float:
    """Map any non-negative ratio onto 0..1, with 1.0 (normal) landing at 0.5."""
    return round(x / (1 + x), 3)


def feel(recent: list[dict], history: list[dict]) -> dict:
    """recent: observations since the last mood. history: older ones, for a baseline."""
    if not recent:
        return {"energy": 0.0, "unease": 1.0, "curiosity": 0.0, "basis": "no observations"}

    rates = [r for r in map(_rate, recent) if r is not None]
    base_rates = [r for r in map(_rate, history) if r is not None]
    # Medians on both sides: a single burst shouldn't make a whole hour feel frantic.
    now_rate = median(rates) if rates else 0.0
    base_rate = median(base_rates) if base_rates else now_rate

    ratio = now_rate / base_rate if base_rate > 0 else (1.0 if now_rate == 0 else 2.0)
    energy = _squash(ratio)

    # Compare like with like: a typical look's longest silence against the usual one.
    # Only a silence far beyond normal (3x) stands out on its own.
    quiets = [o.get("longest_quiet_seconds", 0) for o in recent]
    quiet = median(quiets)
    base_quiet = median([o.get("longest_quiet_seconds", 0) for o in history]) if history else 60
    quiet_ratio = quiet / base_quiet if base_quiet > 0 else 1.0
    unease = _squash(quiet_ratio * 0.5)  # a normal silence feels mildly calm (~0.33)
    if base_quiet > 0 and max(quiets) > 3 * base_quiet:
        unease = max(unease, 0.6)
    if any(o.get("missed_some") for o in recent):
        unease = max(unease, 0.7)

    # Curiosity: how far activity strays from normal, either way, plus epoch turns.
    surprise = abs(math.log(ratio)) if ratio > 0 else 2.0
    curiosity = min(1.0, surprise / 1.5)
    if any(o.get("epoch_turned") for o in recent):
        curiosity = max(curiosity, 0.8)
    if any(o.get("moved_from") for o in recent):
        curiosity = 1.0

    return {
        "energy": energy,
        "unease": round(unease, 3),
        "curiosity": round(curiosity, 3),
        "basis": {
            "tx_per_min": round(now_rate, 2),
            "usual_tx_per_min": round(base_rate, 2),
            "typical_quiet_seconds": quiet,
            "longest_quiet_seconds": max(quiets),
            "usual_quiet_seconds": base_quiet,
            "observations": len(recent),
        },
    }


def instinct_word(f: dict) -> str:
    """A one-word mood from feelings alone, for when Lumen can't think in words."""
    if f["unease"] >= 0.7:
        return "uneasy"
    if f["curiosity"] >= 0.7:
        return "intrigued"
    if f["energy"] >= 0.65:
        return "restless"
    if f["energy"] <= 0.35:
        return "wistful"
    if f["unease"] <= 0.3:
        return "calm"
    return "watchful"
