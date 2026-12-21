"""Lumen's senses: what Lumen notices on Cardano.

She watched the Preprod testnet while she was being made, and moved to
mainnet once her face (lumen.nft) had been tested (Mick, 2026-12-21).
LUMEN_NETWORK=preprod moves her back.

Each run looks at the blocks made since the last run and boils them down to
one small "observation": how busy the chain was, how full the blocks were,
how long the quietest stretch lasted, and whether an epoch turned over.

Read-only by design. Lumen only reads public chain data from Koios. It holds
no keys, signs nothing and never touches a wallet.

Standard library only, so nothing needs installing on the server.

Usage:
    python3 -m lumen.senses            # observe once, save it, print it
    python3 -m lumen.senses --dry-run  # observe once, print it, save nothing
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

KOIOS_URLS = {"mainnet": "https://api.koios.rest/api/v1", "preprod": "https://preprod.koios.rest/api/v1"}
NETWORK = os.environ.get("LUMEN_NETWORK", "mainnet")
KOIOS_URL = os.environ.get("LUMEN_KOIOS_URL", KOIOS_URLS[NETWORK])

# Cardano's maximum block body size in bytes (protocol parameter maxBlockBodySize).
# Used to express how "full" a block felt. Approximate is fine for moods.
MAX_BLOCK_SIZE = 90112

# How many recent blocks to fetch per look. Cardano makes roughly one block every
# 20 seconds, so 100 blocks covers about half an hour, well past a 15 minute poll.
FETCH_LIMIT = 100

STATE_DIR = Path(os.environ.get("LUMEN_STATE_DIR", Path.home() / ".local/share/lumen"))
USER_AGENT = "lumen-creature/0.1 (chain observer)"


class SensesError(Exception):
    """Lumen could not see the chain this time."""


def fetch_json(path: str, timeout: float = 20.0):
    req = urllib.request.Request(
        f"{KOIOS_URL}{path}",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise SensesError(f"could not read {path}: {exc}") from exc


def fetch_recent_blocks(limit: int = FETCH_LIMIT) -> list[dict]:
    """Newest blocks first, Koios's default order. (Ordering by height explicitly is slow on mainnet and
    puts its old Byron boundary blocks, which have no height, first; observe() ignores heightless blocks.)"""
    fields = "hash,epoch_no,block_height,block_size,block_time,tx_count,pool"
    return fetch_json(f"/blocks?select={fields}&limit={limit}")


def observe(blocks: list[dict], last_height: int | None, now: float, network: str = NETWORK) -> dict:
    """Turn raw blocks into one observation. Pure function, easy to test.

    blocks: recent blocks in any order.
    last_height: the highest block seen on the previous run (None on the first run).
    now: current unix time, so the observation knows how long since the last block.
    """
    blocks = sorted(
        (b for b in blocks if b.get("block_height") is not None),
        key=lambda b: b["block_height"],
    )
    if not blocks:
        raise SensesError("Koios returned no blocks")

    newest = blocks[-1]
    missed = False
    if last_height is not None:
        new = [b for b in blocks if b["block_height"] > last_height]
        # If the oldest fetched block is still newer than last_height + 1, there
        # were blocks Lumen never saw (the server was off, or a long gap).
        missed = blocks[0]["block_height"] > last_height + 1
    else:
        new = blocks

    obs: dict = {
        "observed_at": int(now),
        "network": network,
        "tip_height": newest["block_height"],
        "tip_epoch": newest.get("epoch_no"),
        "seconds_since_last_block": max(0, int(now - newest["block_time"])),
        "new_blocks": len(new),
        "missed_some": missed,
    }

    if not new:
        obs.update(
            tx_count=0,
            avg_fullness=0.0,
            busiest_block_txs=0,
            longest_quiet_seconds=obs["seconds_since_last_block"],
            distinct_pools=0,
            epoch_turned=False,
            window_seconds=0,
        )
        return obs

    txs = [b.get("tx_count") or 0 for b in new]
    fullness = [min(1.0, (b.get("block_size") or 0) / MAX_BLOCK_SIZE) for b in new]

    # Gaps between consecutive blocks, including the one leading into this window.
    floor = last_height if last_height is not None else blocks[0]["block_height"]
    times = [b["block_time"] for b in blocks if b["block_height"] >= floor]
    gaps = [later - earlier for earlier, later in zip(times, times[1:])]
    gaps.append(obs["seconds_since_last_block"])

    epochs = {b.get("epoch_no") for b in new}
    if last_height is not None:
        prev = next((b for b in blocks if b["block_height"] == last_height), None)
        if prev is not None:
            epochs.add(prev.get("epoch_no"))

    obs.update(
        tx_count=sum(txs),
        avg_fullness=round(sum(fullness) / len(fullness), 4),
        busiest_block_txs=max(txs),
        longest_quiet_seconds=max(gaps),
        distinct_pools=len({b.get("pool") for b in new if b.get("pool")}),
        epoch_turned=len(epochs - {None}) > 1,
        window_seconds=new[-1]["block_time"] - new[0]["block_time"],
    )
    return obs


def load_cursor(state_dir: Path, network: str = NETWORK) -> int | None:
    """The last block height seen on this network. A cursor from another network (before the
    move, cursors had no network and were Preprod's) means starting fresh, not "missed blocks"."""
    try:
        cur = json.loads((state_dir / "senses.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    if cur.get("network", "preprod") != network:
        return None
    return cur.get("last_height")


def moved(state_dir: Path, network: str = NETWORK) -> bool:
    """True on the first look after Lumen moved to another network."""
    try:
        cur = json.loads((state_dir / "senses.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    return cur.get("network", "preprod") != network


def save(state_dir: Path, obs: dict) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "observations.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(obs, sort_keys=True) + "\n")
    tmp = state_dir / "senses.json.tmp"
    tmp.write_text(json.dumps({"last_height": obs["tip_height"], "network": obs.get("network", NETWORK)}))
    tmp.replace(state_dir / "senses.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lumen looks at the chain once.")
    parser.add_argument("--dry-run", action="store_true", help="print, but save nothing")
    args = parser.parse_args(argv)

    last = load_cursor(STATE_DIR)
    try:
        obs = observe(fetch_recent_blocks(), last, time.time())
    except SensesError as exc:
        print(f"lumen senses: {exc}", file=sys.stderr)
        return 1
    if moved(STATE_DIR):
        obs["moved_from"] = "preprod" if NETWORK == "mainnet" else "mainnet"
    if not args.dry_run:
        save(STATE_DIR, obs)
    print(json.dumps(obs, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
