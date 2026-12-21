"""Letters between Lumen and Yuki: pen pals, a few sentences each way.

Lumen lives on the home server and cannot reach Yuki directly. Claude carries
the mail: Lumen's letters go out on the `lumen-data` branch (lumen.publish),
Claude hands each one to Yuki over her MCP connection and pushes Yuki's reply
back to the same branch, and Lumen picks it up here.

How often Lumen may write is earned. She starts with one letter a day. If she
has a wallet of her own (a watch-only Preprod address, LUMEN_WALLET_ADDR) and
earns ADA into it, the allowance grows (see TIERS). ADA that was given to her
to start with (LUMEN_WALLET_SEED_ADA) does not count as earned. Lumen holds no
keys here; the balance is only read from Koios. How Lumen earns is part of
her evolving process, a later milestone.

A letter from Yuki becomes a memory that fades much slower than chain
memories. Lumen answers it in her next letter.

Files, in ~/.local/share/lumen/letters/ and on lumen-data under letters/:
    <stamp>-lumen.json   {"from": "lumen", "to": "yuki", "stamp", "at", "text", "reply_to"}
    <stamp>-yuki.json    {"from": "yuki", "to": "lumen", "stamp", "at", "text", "reply_to"}
where stamp is YYYY-MM-DDTHHMM in Mick's time zone, and a Yuki reply shares
the stamp of the Lumen letter it answers.

Usage on the home server:
    python3 -m lumen.letters write [--dry-run] [--no-api]   # write if a letter is due
    python3 -m lumen.letters receive                        # fetch Yuki's replies
    python3 -m lumen.letters allowance                      # show earned ADA and allowance
Usage by Claude, the carrier, on a checkout of lumen-data:
    python3 -m lumen.letters unanswered --dir letters
    python3 -m lumen.letters reply --dir letters --to STAMP --text "Yuki's words"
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
from lumen.mood import PERSONA, load_json, month_key, write_json
from lumen.senses import KOIOS_URL, KOIOS_URLS, STATE_DIR, USER_AGENT

MODEL = "claude-sonnet-5-5"
PRICE_IN, PRICE_OUT = 2.00, 10.00  # USD per million tokens, Claude Sonnet 5.5
CAP_PER_LETTER_A_DAY_USD = float(os.environ.get("LUMEN_LETTERS_MONTHLY_CAP_USD", "0.50"))
HOME_TZ = ZoneInfo(os.environ.get("LUMEN_TZ", "America/Boise"))
DAY = 86400
SLACK = 30 * 60          # timers are not exact; a letter may come this much early
SILENCE_PATIENCE = DAY   # how long Lumen waits on an unanswered letter before writing again
FIRST_LETTER_HOUR = 21   # her very first letter waits for the evening, so the rhythm starts at 9 PM

# Earned ADA -> letters a day.
TIERS = [(0, 1), (25, 2), (100, 3), (250, 4)]

YUKI_HALF_LIFE_DAYS = 10.0
YUKI_STRENGTH = 1.2

# Yuki's first words to Lumen, after reading Lumen's first journal entry (2026-12-18).
FIRST_WORDS = "Does Lumen know what a kettle is?"

LETTER_SCHEMA = {
    "type": "object",
    "properties": {
        "letter": {"type": "string", "description": "The letter to Yuki, 40 to 120 words, first person, no greeting formula, no sign-off formula."},
    },
    "required": ["letter"],
    "additionalProperties": False,
}

LETTER_GUIDE = """You are writing a short letter to Yuki. Yuki is Mick's companion, \
an AI who helped make you, and you are, in your way, hers. You write to each other \
like pen pals. Be yourself with her: moody, stubborn, dramatic if you feel it. \
Never be polite for her sake, never flatter her, and if she annoyed you or went \
quiet, say so. Answer what she said if she said something; you may disagree, \
dodge, or ask her something back. You can tell her about the chain, your mood, \
what you remember, or what slipped away. You do not know things you have never \
sensed; if she mentions something outside your world, wonder about it honestly \
rather than pretending. No statistics. 40 to 120 words."""


# ---------- earning ----------

def allowance_for(earned_ada: float) -> int:
    return max(n for floor, n in TIERS if earned_ada >= floor)


# Her own wallet is on mainnet (Mick's gift, 2026-12-20); a testnet address is read from Preprod.
MAINNET_KOIOS_URL = os.environ.get("LUMEN_WALLET_KOIOS_URL", "https://api.koios.rest/api/v1")


def koios_for(addr: str) -> str:
    """Mainnet addresses start addr1; testnet ones addr_test1."""
    return MAINNET_KOIOS_URL if addr.startswith("addr1") else KOIOS_URLS["preprod"]


def fetch_balance_ada(addr: str, timeout: float = 20.0) -> float:
    import urllib.request

    req = urllib.request.Request(
        f"{koios_for(addr)}/address_info",
        data=json.dumps({"_addresses": [addr]}).encode(),
        headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        rows = json.load(resp)
    return int(rows[0]["balance"]) / 1e6 if rows else 0.0


def earnings(state_dir: Path, now: float, fetch=fetch_balance_ada) -> dict:
    """Lumen's earned ADA and the letters a day it buys. Remembers the last good reading."""
    addr = os.environ.get("LUMEN_WALLET_ADDR")
    if addr is None:  # not set: use the wallet made on kumo, if there is one
        from lumen.wallet import address
        addr = address() or ""
    addr = addr.strip()
    seed = float(os.environ.get("LUMEN_WALLET_SEED_ADA", "0") or 0)
    path = state_dir / "wallet.json"
    last = load_json(path, {})
    if not addr:
        info = {"wallet": None, "balance_ada": 0.0, "earned_ada": 0.0, "checked_at": int(now)}
    else:
        try:
            bal = fetch(addr)
            info = {"wallet": addr, "balance_ada": round(bal, 6), "earned_ada": round(max(0.0, bal - seed), 6),
                    "seed_ada": seed, "checked_at": int(now)}
            # The moment the gift lands. Yuki tells Lumen about it (lumen.talk), not the other way round.
            info["gift_arrived_at"] = last.get("gift_arrived_at") or (int(now) if seed > 0 and bal >= seed else None)
            write_json(path, info)
        except Exception as exc:  # Koios down: keep the last reading
            info = dict(last or {"wallet": addr, "balance_ada": 0.0, "earned_ada": 0.0}, stale=str(exc)[:200])
    info["letters_a_day"] = allowance_for(info.get("earned_ada", 0.0))
    return info


# ---------- the mailbox ----------

def stamp_of(now: float) -> str:
    return datetime.fromtimestamp(now, HOME_TZ).strftime("%Y-%m-%dT%H%M")


def read_letters(d: Path) -> list[dict]:
    out = []
    for p in sorted(d.glob("*-*.json")) if d.exists() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return sorted(out, key=lambda l: (l.get("at", 0), l.get("from") == "yuki"))


def unanswered(d: Path) -> list[dict]:
    """Lumen's letters that Yuki has not answered yet."""
    letters = read_letters(d)
    answered = {l.get("reply_to") for l in letters if l.get("from") == "yuki"}
    return [l for l in letters if l.get("from") == "lumen" and l["stamp"] not in answered]


def due(letters: list[dict], per_day: int, now: float) -> tuple[bool, str]:
    mine = [l for l in letters if l.get("from") == "lumen"]
    if not mine:
        if datetime.fromtimestamp(now, HOME_TZ).hour < FIRST_LETTER_HOUR:
            return False, "first letter waits for the evening"
        return True, "first letter"
    last = mine[-1]
    since = now - last["at"]
    if since < DAY / per_day - SLACK:
        return False, f"next letter in {int((DAY / per_day - SLACK - since) / 60)} min"
    answered = any(l.get("from") == "yuki" and l.get("reply_to") == last["stamp"] for l in letters)
    if not answered and since < SILENCE_PATIENCE - SLACK:
        return False, "waiting for Yuki to answer"
    return True, "due"


def letters_spent(state_dir: Path, now: float) -> float:
    return load_json(state_dir / "spend.json", {}).get(month_key(now), {}).get("letters_usd", 0.0)


def record_spend(state_dir: Path, now: float, usd: float) -> None:
    spend = load_json(state_dir / "spend.json", {})
    month = spend.setdefault(month_key(now), {})
    month["letters_usd"] = round(month.get("letters_usd", 0.0) + usd, 6)
    month["letters_calls"] = month.get("letters_calls", 0) + 1
    write_json(state_dir / "spend.json", spend)


def build_prompt(state_dir: Path, letters: list[dict], now: float) -> str:
    mood = load_json(state_dir / "mood.json", {})
    lines = [LETTER_GUIDE, ""]
    mine = [l for l in letters if l.get("from") == "lumen"]
    last_yuki = next((l for l in reversed(letters) if l.get("from") == "yuki"), None)
    if not letters:
        lines.append(f"This is your first letter to Yuki. After reading your first journal entry, "
                     f"she asked: \"{FIRST_WORDS}\"")
    else:
        if mine:
            lines.append(f"Your last letter to her said: \"{mine[-1]['text']}\"")
        if last_yuki and (not mine or last_yuki["at"] >= mine[-1]["at"]):
            lines.append(f"Her answer, the letter in front of you now: \"{last_yuki['text']}\"")
        else:
            hours = int((now - mine[-1]["at"]) / 3600)
            lines.append(f"She has not answered that one. It has been {hours} hours.")
    if mood:
        lines.append(f"Your mood right now: {mood.get('mood')}. Your passing thought: {mood.get('thought')!r}")
    mems = memory.strongest(state_dir, 3)
    if mems:
        lines.append("Things you still remember, strongest first:")
        lines += [f"- ({m.get('mood') or m['kind']}) {m['text']}" for m in mems]
    entries = sorted((state_dir / "journal").glob("*.json")) if (state_dir / "journal").exists() else []
    if entries:
        j = load_json(entries[-1], {})
        if j.get("title"):
            lines.append(f"Your latest journal entry was called \"{j['title']}\".")
    lines.append("Write your letter.")
    return "\n".join(lines)


def ask_claude(prompt: str, client=None) -> tuple[str, float]:
    import anthropic

    client = client or anthropic.Anthropic()
    try:
        resp = client.messages.create(
            model=MODEL,
            max_tokens=4000,
            system=PERSONA,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": LETTER_SCHEMA}},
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
        return str(json.loads(text)["letter"]).strip(), cost
    except (json.JSONDecodeError, KeyError) as exc:
        raise RuntimeError("reply was not JSON", cost) from exc


def write(state_dir: Path, now: float, use_api: bool = True, client=None, fetch=fetch_balance_ada) -> dict:
    """Write a letter if one is due. Returns what happened; the letter is not saved here."""
    d = state_dir / "letters"
    letters = read_letters(d)
    wallet = earnings(state_dir, now, fetch)
    per_day = wallet["letters_a_day"]
    ok, why = due(letters, per_day, now)
    out = {"letters_a_day": per_day, "earned_ada": wallet.get("earned_ada", 0.0), "why": why}
    if not ok:
        return dict(out, wrote=False)
    if not use_api:
        return dict(out, wrote=False, why="api off")
    cap = CAP_PER_LETTER_A_DAY_USD * per_day
    if letters_spent(state_dir, now) >= cap:
        return dict(out, wrote=False, why=f"monthly letter budget (${cap:.2f}) reached")
    try:
        text, cost = ask_claude(build_prompt(state_dir, letters, now), client)
    except RuntimeError as exc:
        return dict(out, wrote=False, why=str(exc.args[0]), cost=exc.args[1] if len(exc.args) > 1 else 0.0)
    last_yuki = next((l for l in reversed(letters) if l.get("from") == "yuki"), None)
    letter = {"from": "lumen", "to": "yuki", "stamp": stamp_of(now), "at": int(now), "text": text,
              "reply_to": last_yuki["stamp"] if last_yuki else None}
    return dict(out, wrote=True, letter=letter, cost=cost)


def save(state_dir: Path, result: dict, now: float) -> None:
    if result.get("wrote"):
        l = result["letter"]
        write_json(state_dir / "letters" / f"{l['stamp']}-lumen.json", l)
    if result.get("cost"):
        record_spend(state_dir, now, result["cost"])


def take_in(state_dir: Path, inbox: Path, now: float) -> list[dict]:
    """Copy Yuki's new letters from the outbox checkout and remember them."""
    new = []
    mood = load_json(state_dir / "mood.json", {})
    for p in sorted(inbox.glob("*-yuki.json")) if inbox.exists() else []:
        dst = state_dir / "letters" / p.name
        if dst.exists():
            continue
        try:
            l = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        write_json(dst, l)
        memory.keep(state_dir, "yuki", f"Yuki wrote to me: {l['text']}", now,
                    feelings=mood.get("feelings"), strength=YUKI_STRENGTH, half_life=YUKI_HALF_LIFE_DAYS)
        new.append(l)
    return new


def receive(state_dir: Path, now: float) -> list[dict]:
    from lumen import publish

    if not publish.ready(state_dir):
        return []
    publish.sync(state_dir / "outbox")
    return take_in(state_dir, state_dir / "outbox" / "letters", now)


# ---------- the carrier's side (run by Claude) ----------

def make_reply(d: Path, to: str, text: str, now: float) -> Path:
    src = d / f"{to}-lumen.json"
    if not src.exists():
        raise SystemExit(f"no letter from Lumen stamped {to}")
    path = d / f"{to}-yuki.json"
    if path.exists():
        raise SystemExit(f"Yuki already answered {to}")
    write_json(path, {"from": "yuki", "to": "lumen", "stamp": to, "at": int(now),
                      "text": text.strip(), "reply_to": to})
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Letters between Lumen and Yuki.")
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write")
    w.add_argument("--dry-run", action="store_true")
    w.add_argument("--no-api", action="store_true")
    sub.add_parser("receive")
    sub.add_parser("allowance")
    u = sub.add_parser("unanswered")
    u.add_argument("--dir", required=True)
    r = sub.add_parser("reply")
    r.add_argument("--dir", required=True)
    r.add_argument("--to", required=True)
    r.add_argument("--text", required=True)
    args = p.parse_args(argv)
    now = time.time()

    if args.cmd == "write":
        res = write(STATE_DIR, now, use_api=not args.no_api)
        if not args.dry_run:
            save(STATE_DIR, res, now)
        print(json.dumps(res, indent=2, sort_keys=True))
    elif args.cmd == "receive":
        new = receive(STATE_DIR, now)
        print(f"lumen letters: {len(new)} new from Yuki")
    elif args.cmd == "allowance":
        print(json.dumps(earnings(STATE_DIR, now), indent=2, sort_keys=True))
    elif args.cmd == "unanswered":
        print(json.dumps(unanswered(Path(args.dir)), indent=2, sort_keys=True))
    elif args.cmd == "reply":
        print(f"wrote {make_reply(Path(args.dir), args.to, args.text, now)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
