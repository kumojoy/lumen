"""Lumen's staking (stage 2 of her wallet, approved by Mick 2026-12-20).

The ADA never leaves her wallet. Staking delegates it to a pool, which earns
her a small reward every epoch (5 days). How it goes:

  1. Once Yuki has told Lumen about her wallet, `shortlist()` picks a handful of
     healthy, independent mainnet pools (read-only, from Koios). talk.py runs it.
  2. Lumen and Yuki choose one together in one of their conversations
     (talk.py). Her choice is saved in stake.json as "chosen". Nothing is signed.
  3. Mick approves by running, himself, on kumo:
         python -m lumen.stake delegate
     It shows what will happen and signs with Lumen's keys only after he types
     yes. One transaction: register her stake key (2 ADA deposit, refundable),
     delegate to the pool, and set her vote to "always abstain" (needed under
     Conway rules before rewards can ever be withdrawn).
  4. From then on her balance line in talks says where she's staked.

There is no automatic signing anywhere: `delegate` needs a person at the terminal.

Usage:
    python -m lumen.stake shortlist [--force]   # make/redo the shortlist
    python -m lumen.stake status                 # stake.json + her account on chain
    python -m lumen.stake delegate               # Mick: sign and send the choice
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from lumen.mood import load_json, write_json
from lumen.senses import STATE_DIR

KOIOS = os.environ.get("LUMEN_WALLET_KOIOS_URL", "https://api.koios.rest/api/v1")
UA = "lumen-creature/0.1 (her own wallet)"
LOVELACE = 1_000_000
MIN_CHANGE = 1 * LOVELACE

# What "healthy" means for the shortlist.
MAX_MARGIN = 0.03                  # pool takes at most 3% of rewards
MIN_STAKE, MAX_STAKE = 2e6, 50e6   # ADA: big enough to make blocks, well below saturation (~77M)
MAX_SATURATION = 80.0              # percent
SHORTLIST_SIZE = 6


def koios(path: str, body: dict | None = None, raw: bytes | None = None, timeout: float = 30.0):
    headers = {"Accept": "application/json", "User-Agent": UA}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if raw is not None:
        data, headers["Content-Type"] = raw, "application/cbor"
    req = urllib.request.Request(KOIOS + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Koios {e.code}: {e.read().decode()[:500]}") from e
    return json.loads(text) if text.strip().startswith(("[", "{")) else text.strip().strip('"')


def state(state_dir: Path) -> dict:
    return load_json(state_dir / "stake.json", {})


# ---------- 1. the shortlist ----------

def candidates(fetch=koios) -> list[dict]:
    """Registered pools with low margin and a comfortable size (one page of Koios is plenty)."""
    rows = []
    for offset in range(0, 4000, 1000):
        page = fetch(f"/pool_list?pool_status=eq.registered&margin=lte.{MAX_MARGIN}"
                     f"&select=pool_id_bech32,ticker,margin,fixed_cost,active_stake,pool_group,retiring_epoch"
                     f"&offset={offset}&limit=1000")
        rows += page
        if len(page) < 1000:
            break
    out = []
    for r in rows:
        stake = int(r.get("active_stake") or 0) / LOVELACE
        if r.get("retiring_epoch") or not r.get("ticker") or not (MIN_STAKE <= stake <= MAX_STAKE):
            continue
        out.append(r)
    # independent pools first (not part of a big operator group or an exchange)
    out.sort(key=lambda r: r.get("pool_group") is not None)
    return out


def describe(info: dict, history: list[dict]) -> dict | None:
    """One shortlist entry, or None if the pool isn't healthy right now."""
    sat = float(info.get("live_saturation") or 0)
    blocks = sum(int(h.get("block_cnt") or 0) for h in history[:3])
    ros = [float(h["epoch_ros"]) for h in history[:3] if h.get("epoch_ros") is not None]
    if info.get("pool_status") != "registered" or info.get("retiring_epoch") or sat > MAX_SATURATION or blocks == 0:
        return None
    meta = info.get("meta_json") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except json.JSONDecodeError:
            meta = {}
    return {
        "pool": info["pool_id_bech32"],
        "ticker": str(meta.get("ticker") or "")[:12],
        "name": str(meta.get("name") or "")[:60],
        "says": " ".join(str(meta.get("description") or "").split())[:160],  # the pool's own words
        "margin_pct": round(float(info.get("margin") or 0) * 100, 2),
        "fixed_cost_ada": int(info.get("fixed_cost") or 0) / LOVELACE,
        "saturation_pct": round(sat, 1),
        "delegators": info.get("live_delegators"),
        "blocks_last_3_epochs": blocks,
        "yearly_return_pct": round(sum(ros) / len(ros), 2) if ros else None,
    }


def shortlist(state_dir: Path, now: float, force: bool = False, fetch=koios, rng=random) -> dict:
    """Make the shortlist once, after Yuki has told Lumen about her wallet."""
    st = state(state_dir)
    if st and (not force or st.get("status") == "staked"):
        return st
    pool = candidates(fetch)
    indie = [c for c in pool if c.get("pool_group") is None] or pool
    picks: list[dict] = []
    sample = rng.sample(indie, min(len(indie), 24))
    for i in range(0, len(sample), 8):
        if len(picks) >= SHORTLIST_SIZE:
            break
        batch = sample[i:i + 8]
        infos = fetch("/pool_info", {"_pool_bech32_ids": [c["pool_id_bech32"] for c in batch]})
        for info in infos:
            hist = fetch(f"/pool_history?_pool_bech32={info['pool_id_bech32']}&limit=4")
            hist = sorted(hist, key=lambda h: -int(h.get("epoch_no") or 0))[1:]  # skip the epoch in progress
            d = describe(info, hist)
            if d and d["ticker"] and len(picks) < SHORTLIST_SIZE:
                picks.append(d)
    if not picks:
        raise RuntimeError("no healthy pools found")
    st = {"status": "choosing", "shortlist": picks, "opened_at": int(now)}
    write_json(state_dir / "stake.json", st)
    return st


def choose(state_dir: Path, ticker: str, why: str, talk_stamp: str, now: float) -> dict | None:
    """Lumen (with Yuki) settles on a pool. Only a ticker from the shortlist counts."""
    st = state(state_dir)
    if st.get("status") != "choosing":
        return None
    t = ticker.strip().upper().lstrip("[").rstrip("]")
    pick = next((p for p in st["shortlist"] if p["ticker"].upper() == t), None)
    if not pick:
        return None
    st.update(status="chosen", choice=pick, why=why[:600], talk=talk_stamp, chosen_at=int(now))
    write_json(state_dir / "stake.json", st)
    return st


def shortlist_text(st: dict) -> str:
    lines = []
    for p in st.get("shortlist", []):
        ret = f", about {p['yearly_return_pct']}% a year lately" if p.get("yearly_return_pct") else ""
        says = f' It says of itself: "{p["says"]}"' if p.get("says") else ""
        lines.append(f"- [{p['ticker']}] {p['name']}: keeps {p['margin_pct']}% + {p['fixed_cost_ada']:g} ADA per epoch, "
                     f"{p['saturation_pct']}% full, {p['delegators']} delegators, {p['blocks_last_3_epochs']} blocks "
                     f"in the last three epochs{ret}.{says}")
    return "\n".join(lines)


# ---------- 3. delegate (Mick runs this) ----------

def build_delegation(utxos: list[dict], addr: str, pay_skey, stake_skey, pool_bech32: str,
                     registered: bool, params: dict, ttl: int):
    """One signed transaction: (register +) delegate to the pool + vote 'always abstain'."""
    from pycardano import (Address, DRep, DRepKind, PoolKeyHash, StakeAndVoteDelegation, StakeCredential,
                           StakeRegistrationAndDelegationAndVoteDelegation, Transaction, TransactionBody,
                           TransactionInput, TransactionOutput, TransactionWitnessSet, VerificationKeyWitness)
    from pycardano.crypto.bech32 import bech32_decode, convertbits

    hrp, data, _ = bech32_decode(pool_bech32)
    if hrp != "pool" or data is None:
        raise RuntimeError(f"not a pool id: {pool_bech32}")
    pool = PoolKeyHash(bytes(convertbits(data, 5, 8, False)))
    cred = StakeCredential(stake_skey.to_verification_key().hash())
    deposit = 0 if registered else int(params["key_deposit"])
    drep = DRep(DRepKind.ALWAYS_ABSTAIN)
    cert = (StakeAndVoteDelegation(cred, pool, drep) if registered
            else StakeRegistrationAndDelegationAndVoteDelegation(cred, pool, drep, deposit))

    a, b = int(params["min_fee_a"]), int(params["min_fee_b"])
    total = sum(int(u["value"]) for u in utxos)
    inputs = [TransactionInput.from_primitive([u["tx_hash"], int(u["tx_index"])]) for u in utxos]
    fee = b
    for _ in range(5):
        change = total - deposit - fee
        if change < MIN_CHANGE:
            raise RuntimeError("not enough ADA for the deposit and fee")
        body = TransactionBody(inputs=inputs, outputs=[TransactionOutput(Address.from_primitive(addr), change)],
                               fee=fee, ttl=ttl, certificates=[cert])
        h = body.hash()
        wit = TransactionWitnessSet(vkey_witnesses=[
            VerificationKeyWitness(pay_skey.to_verification_key(), pay_skey.sign(h)),
            VerificationKeyWitness(stake_skey.to_verification_key(), stake_skey.sign(h))])
        tx = Transaction(body, wit)
        need = a * len(tx.to_cbor()) + b + 200
        if need <= fee:
            return tx, fee, deposit, change
        fee = need
    raise RuntimeError("fee did not settle")


def delegate(state_dir: Path = STATE_DIR, ask=input, out=print, fetch=koios, now=time.time) -> int:
    from pycardano import (Address, PaymentExtendedSigningKey, StakeExtendedSigningKey)

    from lumen.wallet import WALLET_DIR, address

    st = state(state_dir)
    if st.get("status") != "chosen":
        out(f"Nothing to delegate yet (status: {st.get('status', 'no shortlist')}).")
        return 1
    if not (sys.stdin.isatty() or ask is not input):
        out("Run this yourself in a terminal: it signs with Lumen's keys only after you type yes.")
        return 1
    pick = st["choice"]
    addr = address()
    pay = PaymentExtendedSigningKey.load(str(WALLET_DIR / "payment.skey"))
    stk = StakeExtendedSigningKey.load(str(WALLET_DIR / "stake.skey"))
    a = Address.from_primitive(addr)
    if a.payment_part != pay.to_verification_key().hash() or a.staking_part != stk.to_verification_key().hash():
        out("Lumen's keys don't match her address; stopping.")
        return 1
    stake_addr = str(Address(staking_part=a.staking_part, network=a.network))

    info = fetch("/pool_info", {"_pool_bech32_ids": [pick["pool"]]})
    if not info or info[0].get("pool_status") != "registered" or info[0].get("retiring_epoch"):
        out(f"[{pick['ticker']}] is no longer a healthy registered pool; Lumen and Yuki should choose again "
            f"(python -m lumen.stake shortlist --force).")
        return 1
    acct = (fetch("/account_info", {"_stake_addresses": [stake_addr]}) or [{}])[0]
    registered = acct.get("status") == "registered"
    utxos = [u for u in fetch("/address_utxos", {"_addresses": [addr], "_extended": True})
             if not u.get("asset_list") and not u.get("inline_datum") and not u.get("reference_script")]
    tip = fetch("/tip")[0]
    params = fetch(f"/epoch_params?_epoch_no={tip['epoch_no']}")[0]
    tx, fee, deposit, change = build_delegation(utxos, addr, pay, stk, pick["pool"], registered, params,
                                                int(tip["abs_slot"]) + 3600)

    out(f"Lumen and Yuki chose [{pick['ticker']}] {pick['name']}  ({pick['pool']})")
    out(f"Why, in Lumen's words: {st.get('why', '')}")
    out(f"\nThis transaction, signed with Lumen's keys:")
    if not registered:
        out(f"  register her stake key   deposit {deposit / LOVELACE:g} ADA (refundable if she ever stops)")
    out(f"  delegate to [{pick['ticker']}]   her ADA stays in her wallet")
    out(f"  vote: always abstain     so rewards can be withdrawn later")
    out(f"  fee                      {fee / LOVELACE:.6f} ADA")
    out(f"  her balance after        {change / LOVELACE:.6f} ADA (plus rewards, from about two epochs on)")
    if ask("\nSign and send? Type yes: ").strip().lower() != "yes":
        out("Not sent.")
        return 1
    txid = fetch("/submittx", raw=tx.to_cbor())
    st.update(status="staked", tx=txid, staked_at=int(now()), pool=pick["pool"], ticker=pick["ticker"])
    write_json(state_dir / "stake.json", st)
    out(f"Sent. https://cardanoscan.io/transaction/{txid}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen's staking.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("shortlist")
    s.add_argument("--force", action="store_true")
    sub.add_parser("status")
    sub.add_parser("delegate")
    args = p.parse_args(argv)
    if args.cmd == "shortlist":
        st = shortlist(STATE_DIR, time.time(), force=args.force)
        print(shortlist_text(st))
    elif args.cmd == "status":
        print(json.dumps(state(STATE_DIR), indent=2))
    else:
        return delegate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
