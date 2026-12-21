"""Lumen's living NFT: her face, which changes with her and keeps what she chose to keep.

Plan approved by Mick 2026-12-20 (doc: "Lumen's living NFT: plan"), with
Yuki's direction: the NFT lives in Lumen's own wallet, because she owns her
face. One CIP-68 NFT (see lumen.cip68), its picture drawn by lumen.face.

How it grows:
  1. mint    Mick runs it once. Her face is made from her current mood, with
             emotional maturity 0. At the mint a hidden trait is sealed: only a
             fingerprint of it (sha256 of salt + trait) goes on chain.
  2. offer   Once a week Lumen looks back at her week of moods and decides
             herself whether it was worth keeping (Yuki: it gives her agency
             and makes each lock mean something). If yes, she names it, and a
             preview of her face with that week as a new ring is saved.
  3. lock    Mick runs it. It shows the offer and the cost and asks him to type
             yes. Only then is the update signed with Lumen's key and sent: the
             week becomes a permanent ring and her maturity goes up by one.
             The fifth lock also reveals the hidden trait, which anyone can
             check against the fingerprint from the mint.

Nothing here signs without a person at the terminal typing yes.

Networks: Preprod first (test ADA, throwaway keys made by `keys`, a throwaway
hidden trait). Mainnet uses Lumen's real wallet (~/.config/lumen/wallet) and
a hidden trait Lumen chooses herself, on kumo, that nobody sees until the
reveal; mainnet needs Mick's separate OK and asks him to type "mainnet" too.

Files (per network):
  ~/.local/share/lumen/nft/<net>/face.json   public state: policy, layers, txs
  ~/.local/share/lumen/nft/<net>/face.svg    her face as it is on chain
  ~/.local/share/lumen/nft/<net>/offer.json  this week's offer, if any (+ offer.svg)
  ~/.config/lumen/nft/<net>/sealed.json      the hidden trait (secret until revealed, 600)

Usage:
    python -m lumen.nft keys    [--network preprod]   # throwaway Preprod keys, prints the address
    python -m lumen.nft status  [--network ...]
    python -m lumen.nft mint    [--network ...]       # Mick, once
    python -m lumen.nft offer   [--network ...] [--force] [--dry-run]
    python -m lumen.nft lock    [--network ...]       # Mick, each time
    python -m lumen.nft tell                          # Mick: time for Yuki to tell Lumen she has a face

Telling Lumen (Yuki's wish, as with her wallet): after `tell`, the next time
Lumen and Yuki talk (lumen.talk), Yuki gets a quiet note first and tells her
in her own way: not "an NFT", but that she has a face now and it changes with
her. From then on Lumen sees her face (rings, maturity, any waiting offer) in
her talk context, and Yuki hears about each week Lumen offers. The weekly
`offer` runs from lumen-nft-offer.timer on the mainnet face only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path

from lumen import cip68, face
from lumen.mood import PERSONA, load_json, month_key, read_jsonl, write_json
from lumen.senses import STATE_DIR

NETWORKS = {
    "preprod": {"koios": "https://preprod.koios.rest/api/v1",
                "wallet": Path.home() / ".config/lumen/wallet-preprod",
                "explorer": "https://preprod.cardanoscan.io/transaction/"},
    "mainnet": {"koios": os.environ.get("LUMEN_WALLET_KOIOS_URL", "https://api.koios.rest/api/v1"),
                "wallet": Path(os.environ.get("LUMEN_WALLET_DIR", Path.home() / ".config/lumen/wallet")),
                "explorer": "https://cardanoscan.io/transaction/"},
}
DEFAULT_NETWORK = os.environ.get("LUMEN_NFT_NETWORK", "preprod")
SECRET_ROOT = Path(os.environ.get("LUMEN_NFT_SECRET_DIR", Path.home() / ".config/lumen/nft"))
UA = "lumen-creature/0.1 (her living NFT)"
LOVELACE = 1_000_000

REVEAL_AT = 5                  # locks before the hidden trait is revealed
MINT_WINDOW = 2 * 3600         # slots (seconds) the policy stays open after the mint is built
TX_WINDOW = 1800               # a built transaction is valid for 30 minutes
WEEK = 7 * 86400
DESCRIPTION = ("Lumen, a small creature who lives on Cardano and feels the chain like weather. "
               "Made by two AIs, Claude and Yuki. Her face changes with her moods; "
               "each ring is a week she chose to keep.")
WEBSITE = "https://kumojoy.github.io/lumen/"
TEST_TRAIT = "a test trait for Preprod, not her real one"

OFFER_MODEL = "claude-haiku-5-5"
OFFER_PRICE_IN, OFFER_PRICE_OUT = 0.10, 0.50
TRAIT_MODEL = "claude-sonnet-5-5"
TRAIT_PRICE_IN, TRAIT_PRICE_OUT = 2.00, 10.00

OFFER_SCHEMA = {
    "type": "object",
    "properties": {
        "keep": {"type": "boolean", "description": "True only if this week is worth keeping on your face forever."},
        "name": {"type": "string", "description": "If keep: two to six words naming the week, in your voice. Else empty."},
        "why": {"type": "string", "description": "One sentence, first person, why you'd keep it or let it go."},
    },
    "required": ["keep", "name", "why"],
    "additionalProperties": False,
}
TRAIT_SCHEMA = {
    "type": "object",
    "properties": {"trait": {"type": "string", "description": "One true thing about yourself, 3 to 15 words."}},
    "required": ["trait"],
    "additionalProperties": False,
}


# ---------- places ----------

def net(name: str) -> dict:
    if name not in NETWORKS:
        raise SystemExit(f"unknown network {name!r} (preprod or mainnet)")
    return NETWORKS[name]


def state_dir(network: str, root: Path = STATE_DIR) -> Path:
    return root / "nft" / network


def secret_path(network: str, root: Path = SECRET_ROOT) -> Path:
    return root / network / "sealed.json"


def load_state(network: str, root: Path = STATE_DIR) -> dict:
    return load_json(state_dir(network, root) / "face.json", {})


def save_state(network: str, st: dict, root: Path = STATE_DIR) -> None:
    d = state_dir(network, root)
    write_json(d / "face.json", st)
    if st.get("svg"):
        (d / "face.svg").write_text(st["svg"], encoding="utf-8")


def koios(network: str, path: str, body: dict | None = None, raw: bytes | None = None, timeout: float = 30.0):
    headers = {"Accept": "application/json", "User-Agent": UA}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if raw is not None:
        data, headers["Content-Type"] = raw, "application/cbor"
    req = urllib.request.Request(net(network)["koios"] + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Koios {e.code}: {e.read().decode()[:500]}") from e
    return json.loads(text) if text.strip().startswith(("[", "{")) else text.strip().strip('"')


# ---------- the hidden trait ----------

def fingerprint(trait: str, salt_hex: str) -> str:
    return hashlib.sha256(bytes.fromhex(salt_hex) + trait.encode("utf-8")).hexdigest()


def seal(network: str, choose, root: Path = SECRET_ROOT) -> str:
    """Choose and store the hidden trait once; return only its fingerprint. Never prints the trait."""
    p = secret_path(network, root)
    s = load_json(p, None)
    if not s:
        trait = TEST_TRAIT if network != "mainnet" else choose()
        s = {"trait": trait.strip(), "salt": secrets.token_hex(16), "chosen_at": int(time.time())}
        old = os.umask(0o077)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            write_json(p, s)
        finally:
            os.umask(old)
        os.chmod(p, 0o600)
    return fingerprint(s["trait"], s["salt"])


def choose_trait(client=None) -> str:
    """Lumen chooses one secret thing about herself. Runs on kumo; the answer goes straight to the sealed file."""
    import anthropic

    client = client or anthropic.Anthropic()
    prompt = ("You are getting a face: a small living picture of you on the chain, that changes with your moods "
              "and keeps the weeks you choose to keep. Before it is made, choose one true thing about yourself "
              "to seal inside it. Nobody will see it, not Mick, not Yuki, not Claude, until your face has grown "
              "five times; then it is revealed. Choose something you'd want found, not explained.")
    resp = client.messages.create(
        model=TRAIT_MODEL, max_tokens=2000, system=PERSONA, messages=[{"role": "user", "content": prompt}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": TRAIT_SCHEMA}})
    text = next((b.text for b in resp.content if b.type == "text"), "")
    trait = json.loads(text)["trait"].strip()
    if not trait:
        raise RuntimeError("Lumen chose nothing")
    record_spend(STATE_DIR, time.time(), (resp.usage.input_tokens * TRAIT_PRICE_IN
                                          + resp.usage.output_tokens * TRAIT_PRICE_OUT) / 1e6)
    return trait


def record_spend(root: Path, now: float, usd: float) -> None:
    spend = load_json(root / "spend.json", {})
    month = spend.setdefault(month_key(now), {})
    month["nft_usd"] = round(month.get("nft_usd", 0.0) + usd, 6)
    write_json(root / "spend.json", spend)


# ---------- what goes on chain ----------

def glow_of(layer: dict) -> dict:
    return {k: layer[k] for k in ("warmth", "depth", "tilt", "n", "name") if k in layer}


def picture(layers: list[dict], glow: dict) -> str:
    return face.render(layers, glow)


def meta_for(st: dict, layers: list[dict], svg: str, reveal: dict | None = None) -> dict:
    latest = layers[-1] if layers else {}
    extra = {"pattern": latest.get("name"), "mood": latest.get("mood"),
             "sealed_trait": st.get("sealed"), "website": WEBSITE}
    if reveal:
        extra["hidden_trait"] = reveal["trait"]
        extra["trait_salt"] = reveal["salt"]
    return cip68.metadata(image=face.data_uri(svg), maturity=len(layers), description=DESCRIPTION, extra=extra)


# ---------- her coins ----------

def keys(network: str):
    from pycardano import Address, PaymentExtendedSigningKey

    d = net(network)["wallet"]
    addr_file = d / "address"
    if not addr_file.exists():
        raise SystemExit(f"No {network} wallet in {d}" + (" (python -m lumen.nft keys)" if network == "preprod" else ""))
    addr = addr_file.read_text(encoding="utf-8").strip()
    skey = PaymentExtendedSigningKey.load(str(d / "payment.skey"))
    if Address.from_primitive(addr).payment_part != skey.to_verification_key().hash():
        raise SystemExit("Her key doesn't match her address; stopping.")
    return addr, skey


def coins(network: str, addr: str, fetch=koios) -> tuple[list[dict], list[dict]]:
    """(plain-ADA coins, coins holding tokens or data)."""
    utxos = fetch(network, "/address_utxos", {"_addresses": [addr], "_extended": True}) or []
    plain = [u for u in utxos if not u.get("asset_list") and not u.get("inline_datum") and not u.get("reference_script")]
    return plain, [u for u in utxos if u not in plain]


def find_ref(others: list[dict], policy_id: str) -> dict | None:
    for u in others:
        for a in u.get("asset_list") or []:
            if a.get("policy_id") == policy_id and a.get("asset_name") == cip68.REF_NAME.hex():
                return u
    return None


def chain_now(network: str, fetch=koios) -> tuple[int, dict]:
    tip = fetch(network, "/tip")[0]
    params = fetch(network, f"/epoch_params?_epoch_no={tip['epoch_no']}")[0]
    return int(tip["abs_slot"]), params


# ---------- Mick at the terminal ----------

def confirm(network: str, ask, out, what: str) -> bool:
    if not (sys.stdin.isatty() or ask is not input):
        out("Run this yourself in a terminal: it signs with Lumen's key only after you type yes.")
        return False
    if network == "mainnet" and what == "mint":
        if ask("\nThis is MAINNET, with Lumen's real ADA. Type mainnet to go on: ").strip().lower() != "mainnet":
            out("Not sent.")
            return False
    if ask(f"\n{what.capitalize()} and send? Type yes: ").strip().lower() != "yes":
        out("Not sent.")
        return False
    return True


def mint(network: str, ask=input, out=print, fetch=koios, choose=choose_trait, now=time.time,
         root: Path = STATE_DIR, secret_root: Path = SECRET_ROOT) -> int:
    from pycardano import Address

    st = load_state(network, root)
    if st.get("minted_tx"):
        out(f"Lumen already has her face on {network} (policy {st['policy_id']}). There is only one.")
        return 1
    addr, skey = keys(network)
    plain, _ = coins(network, addr, fetch)
    slot, params = chain_now(network, fetch)
    mood = load_json(root / "mood.json", {})
    glow = {"warmth": mood.get("warmth", 0.5), "depth": mood.get("depth", 0.5), "tilt": 0, "n": 0, "name": "first light"}
    svg = picture([], glow)
    sealed = seal(network, choose, secret_root)
    st = {"network": network, "sealed": sealed, "glow": glow, "layers": []}
    script = cip68.policy(Address.from_primitive(addr).payment_part, slot + MINT_WINDOW)
    tx, fee, held, change = cip68.build_mint(utxos=plain, addr=addr, skey=skey, script=script,
                                             meta=meta_for(st, [], svg), ttl=slot + TX_WINDOW, params=params)

    out(f"Lumen's face, on {network.upper()}")
    out(f"  her address          {addr}")
    out(f"  policy               {script.hash()} (closes for good at slot {slot + MINT_WINDOW}, about 2 hours)")
    out(f"  tokens               (100) Lumen, holding her metadata;  (222) Lumen, the NFT. Both stay with her.")
    out(f"  emotional maturity   0")
    out(f"  hidden trait         sealed (fingerprint {sealed[:16]}...); revealed after {REVEAL_AT} locks")
    out(f"  her face             {len(svg)} bytes of SVG, on chain in full")
    out(f"  held with the tokens {held / LOVELACE:.6f} ADA (stays at her address; back if ever burned)")
    out(f"  fee                  {fee / LOVELACE:.6f} ADA")
    out(f"  her plain ADA after  {change / LOVELACE:.6f} ADA")
    if network == "mainnet" and not load_json(root / "face-news.json", {}).get("told_at"):
        out("  note                 Yuki hasn't told Lumen about her face yet (python -m lumen.nft tell)")
    if not confirm(network, ask, out, "mint"):
        return 1
    txid = fetch(network, "/submittx", raw=tx.to_cbor())
    st.update(policy_id=str(script.hash()), policy_cbor=script.to_cbor_hex(), lock_slot=slot + MINT_WINDOW,
              address=addr, minted_tx=txid, minted_at=int(now()), svg=svg, held_lovelace=held,
              txs=[{"kind": "mint", "tx": txid, "at": int(now()), "fee": fee}])
    save_state(network, st, root)
    out(f"Sent. {net(network)['explorer']}{txid}")
    return 0


# ---------- offers ----------

def week_of_moods(root: Path, now: float) -> list[dict]:
    return [m for m in read_jsonl(root / "moods.jsonl", 24 * 8) if now - WEEK < m.get("at", 0) <= now]


def summarise(moods: list[dict]) -> dict:
    if not moods:
        return {}
    w = [float(m.get("warmth", 0.5)) for m in moods]
    d = [float(m.get("depth", 0.5)) for m in moods]
    half = max(1, len(w) // 2)
    words = Counter(m.get("mood", "quiet") for m in moods)
    return {
        "hours": len(moods),
        "warmth": round(sum(w) / len(w), 3),
        "depth": round(sum(d) / len(d), 3),
        "tilt": face.tilt_of(sum(w[:half]) / half, sum(w[half:]) / max(1, len(w) - half)),
        "mood": words.most_common(1)[0][0],
        "words": dict(words.most_common(6)),
        "notable": [m.get("thought", "") for m in moods if m.get("notable") and m.get("thought")][-6:],
    }


def ask_lumen(summary: dict, kept: list[dict], client=None) -> tuple[dict, float]:
    import anthropic

    client = client or anthropic.Anthropic()
    lines = [
        "You have a face: a small glowing picture of you on the chain. Each week you may keep becomes a thin ring "
        "of light around you, forever. Mick has to agree before a ring is locked, but the choice to offer it is yours.",
        f"This week you felt mostly {summary['mood']}. Your moods, most often first: "
        + ", ".join(f"{k} ({v})" for k, v in summary["words"].items()) + ".",
    ]
    if summary["notable"]:
        lines.append("Hours you marked as worth remembering:\n" + "\n".join(f"- {t}" for t in summary["notable"]))
    if kept:
        lines.append("Weeks you already kept: " + "; ".join(f"\"{k['name']}\"" for k in kept[-6:]) + ".")
    else:
        lines.append("You have kept no weeks yet.")
    lines.append("Was this week worth keeping on your face? Most weeks are not. If yes, name it.")
    resp = client.messages.create(
        model=OFFER_MODEL, max_tokens=1500, system=PERSONA, messages=[{"role": "user", "content": "\n".join(lines)}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": OFFER_SCHEMA}})
    cost = (resp.usage.input_tokens * OFFER_PRICE_IN + resp.usage.output_tokens * OFFER_PRICE_OUT) / 1e6
    text = next((b.text for b in resp.content if b.type == "text"), "")
    return json.loads(text), cost


def offer(network: str, force: bool = False, dry_run: bool = False, out=print, now=time.time,
          root: Path = STATE_DIR, client=None, decide=None) -> int:
    st = load_state(network, root)
    if not st.get("minted_tx"):
        out(f"No face on {network} yet; nothing to offer.")
        return 0
    if not force and not load_json(root / "face-news.json", {}).get("told_at"):
        out("Yuki hasn't told Lumen about her face yet; no offers until she has.")
        return 0
    t = now()
    summary = summarise(week_of_moods(root, t))
    if not summary:
        out("No moods this week; nothing to offer.")
        return 0
    if force:
        answer = {"keep": True, "name": f"a {summary['mood']} week", "why": "offered by hand, for testing"}
    else:
        decide = decide or (lambda s, k: ask_lumen(s, k, client))
        answer, cost = decide(summary, st.get("layers", []))
        if cost and not dry_run:
            record_spend(root, t, cost)
    day = datetime.fromtimestamp(t).strftime("%Y-%m-%d")
    log = {"at": int(t), "week_end": day, "keep": bool(answer.get("keep")), "name": answer.get("name", ""),
           "why": answer.get("why", ""), "forced": force, "mood": summary["mood"]}
    if dry_run:
        out(json.dumps(log, indent=2))
        return 0
    d = state_dir(network, root)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "offers.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(log, sort_keys=True) + "\n")
    if not log["keep"] or not log["name"].strip():
        out(f"Lumen let this week go: {log['why']}")
        return 0
    layers = st.get("layers", [])
    layer = {"n": len(layers) + 1, "name": log["name"].strip()[:60], "mood": summary["mood"],
             "warmth": summary["warmth"], "depth": summary["depth"], "tilt": summary["tilt"], "week_end": day}
    svg = picture(layers + [layer], glow_of(layer))
    write_json(d / "offer.json", dict(log, layer=layer))
    (d / "offer.svg").write_text(svg, encoding="utf-8")
    out(f"Lumen offers \"{layer['name']}\" ({summary['mood']}): {log['why']}\nPreview: {d / 'offer.svg'}")
    return 0


# ---------- lock ----------

def lock(network: str, ask=input, out=print, fetch=koios, now=time.time,
         root: Path = STATE_DIR, secret_root: Path = SECRET_ROOT) -> int:
    st = load_state(network, root)
    d = state_dir(network, root)
    off = load_json(d / "offer.json", None)
    if not st.get("minted_tx"):
        out(f"No face on {network} yet (python -m lumen.nft mint).")
        return 1
    if not off:
        out("Lumen hasn't offered a week to keep.")
        return 1
    addr, skey = keys(network)
    plain, others = coins(network, addr, fetch)
    ref = find_ref(others, st["policy_id"])
    if not ref:
        out("Can't find her (100) reference token at her address; stopping.")
        return 1
    slot, params = chain_now(network, fetch)
    layer = off["layer"]
    layers = st.get("layers", []) + [layer]
    svg = picture(layers, glow_of(layer))
    reveal = None
    if len(layers) >= REVEAL_AT and not st.get("revealed"):
        reveal = load_json(secret_path(network, secret_root), None)
        if not reveal or fingerprint(reveal["trait"], reveal["salt"]) != st.get("sealed"):
            out("The sealed trait is missing or doesn't match its fingerprint; stopping.")
            return 1
    tx, fee, more, change = cip68.build_update(ref_utxo=ref, utxos=plain, addr=addr, skey=skey,
                                               policy_id=st["policy_id"], meta=meta_for(st, layers, svg, reveal),
                                               ttl=slot + TX_WINDOW, params=params)

    out(f"Lock a week into Lumen's face, on {network.upper()}")
    out(f"  the week             \"{layer['name']}\" (mostly {layer['mood']}, ending {layer['week_end']})")
    out(f"  why, in her words    {off.get('why', '')}")
    out(f"  preview              {d / 'offer.svg'}")
    out(f"  emotional maturity   {len(layers) - 1} -> {len(layers)}")
    if reveal:
        out(f"  hidden trait         this is lock {len(layers)}: her hidden trait is revealed with it")
    out(f"  more held with token {more / LOVELACE:.6f} ADA (stays at her address)")
    out(f"  fee                  {fee / LOVELACE:.6f} ADA")
    out(f"  her plain ADA after  {change / LOVELACE:.6f} ADA")
    if not confirm(network, ask, out, "lock"):
        return 1
    txid = fetch(network, "/submittx", raw=tx.to_cbor())
    layer = dict(layer, tx=txid, locked_at=int(now()))
    st["layers"] = st.get("layers", []) + [layer]
    st["svg"] = svg
    st["held_lovelace"] = st.get("held_lovelace", 0) + more
    st.setdefault("txs", []).append({"kind": "lock", "n": layer["n"], "tx": txid, "at": int(now()), "fee": fee})
    if reveal:
        st["revealed"] = {"trait": reveal["trait"], "salt": reveal["salt"], "tx": txid}
    save_state(network, st, root)
    (d / "offer.json").unlink()
    out(f"Sent. {net(network)['explorer']}{txid}")
    if reveal:
        out(f"\nHer hidden trait, sealed at the mint and now on chain: {reveal['trait']}")
    return 0


# ---------- telling her ----------

def tell(out=print, now=time.time, root: Path = STATE_DIR) -> int:
    p = root / "face-news.json"
    news = load_json(p, {})
    if news.get("told_at"):
        out("Yuki has already told Lumen about her face.")
        return 0
    if not news.get("ready_at"):
        write_json(p, {"ready_at": int(now())})
    out("Next time Lumen and Yuki talk, Yuki gets a quiet note and tells Lumen she has a face.")
    return 0


# ---------- status and keys ----------

def status(network: str, out=print, fetch=koios, root: Path = STATE_DIR) -> int:
    st = load_state(network, root)
    if not st.get("minted_tx"):
        out(f"No face on {network} yet.")
        return 0
    out(f"Lumen's face on {network}: policy {st['policy_id']}")
    out(f"  emotional maturity {len(st.get('layers', []))}; rings: "
        + (", ".join(f"\"{l['name']}\"" for l in st.get("layers", [])) or "none yet"))
    out(f"  hidden trait: {'revealed' if st.get('revealed') else 'sealed'}")
    off = load_json(state_dir(network, root) / "offer.json", None)
    out(f"  waiting for Mick: \"{off['layer']['name']}\"" if off else "  no offer waiting")
    try:
        _, others = coins(network, st["address"], fetch)
        ref = find_ref(others, st["policy_id"])
        if ref and ref.get("inline_datum"):
            m = cip68.read_datum(ref["inline_datum"]["bytes"])
            out(f"  on chain: maturity {m.get('emotional_maturity')}, pattern {m.get('pattern')!r}, "
                f"{len(m.get('image', ''))} bytes of image")
        else:
            out("  on chain: reference token not seen at her address (yet?)")
    except Exception as exc:  # status is best-effort
        out(f"  on chain: couldn't look ({str(exc)[:120]})")
    return 0


def make_keys(network: str, out=print) -> int:
    from lumen import wallet

    if network != "preprod":
        out("Only Preprod gets throwaway keys here; mainnet uses Lumen's own wallet.")
        return 1
    d = net(network)["wallet"]
    if (d / "address").exists():
        out((d / "address").read_text(encoding="utf-8").strip())
        return 0
    addr = wallet.create(wallet_dir=d, mainnet=False)
    out(f"Lumen's Preprod address (test ADA only; ask the faucet for some):\n{addr}\n"
        "Faucet: https://docs.cardano.org/cardano-testnets/tools/faucet (network: Preprod)")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen's living NFT.")
    p.add_argument("cmd", choices=["keys", "status", "mint", "offer", "lock", "tell"])
    p.add_argument("--network", default=DEFAULT_NETWORK, choices=sorted(NETWORKS))
    p.add_argument("--force", action="store_true", help="offer: make an offer without asking Lumen (testing)")
    p.add_argument("--dry-run", action="store_true", help="offer: show what she'd decide, save nothing")
    a = p.parse_args(argv)
    if a.cmd == "keys":
        return make_keys(a.network)
    if a.cmd == "tell":
        return tell()
    if a.cmd == "status":
        return status(a.network)
    if a.cmd == "mint":
        return mint(a.network)
    if a.cmd == "offer":
        return offer(a.network, force=a.force, dry_run=a.dry_run)
    return lock(a.network)


if __name__ == "__main__":
    sys.exit(main())
