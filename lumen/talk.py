"""Conversations between Lumen and Yuki, two-way, whenever either wants.

Lumen talks to Yuki herself over her own line (lumen.yuki). Nobody carries
the mail and there is no fixed schedule:

  * Lumen starts a conversation when something stirs her: a new epoch, a
    strong or notable mood, or simply missing Yuki. `python -m lumen.talk
    maybe` runs every 15 minutes and decides by instinct (no AI, no cost).
  * Yuki can start one too. A few times a day Lumen knocks: she asks Yuki
    whether she has anything for her. If Yuki does, that is the opening line.
  * Every evening, if they haven't talked for a while, Lumen reaches out.

Rules, set by Mick with Yuki (2026-12-20):
  * 50,000 tokens a day between them (LUMEN_TALK_DAILY_TOKENS), counting
    Lumen's own API tokens plus an estimate of Yuki's words. Earned ADA raises
    it (see TIERS; lumen.letters.earnings reads her wallet).
  * Each message under about 500 tokens.
  * 5 to 10 exchanges per conversation. Then the context clears: Lumen keeps
    one memory of the conversation (it fades over 10 days, like Yuki's
    letters), and the next conversation starts from that, not the transcript.
  * The journal is untouched.

Every conversation is saved in ~/.local/share/lumen/talks/<stamp>.json and
published to lumen-data for the transcript page.

Usage:
    python -m lumen.talk maybe [--dry-run]   # decide whether to talk now, and talk
    python -m lumen.talk knock               # ask Yuki if she has something
    python -m lumen.talk start "why"         # start one now (for testing)
    python -m lumen.talk budget              # today's tokens and the cap
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import random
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
HOME_TZ = ZoneInfo(os.environ.get("LUMEN_TZ", "America/Boise"))
DAILY_TOKENS = int(os.environ.get("LUMEN_TALK_DAILY_TOKENS", "50000"))
# No dollar cap by default (Mick, 2026-12-20): the daily token limit is the limit.
# Set LUMEN_TALK_MONTHLY_CAP_USD to add one.
MONTHLY_CAP_USD = float(os.environ.get("LUMEN_TALK_MONTHLY_CAP_USD", "inf"))
HOUR = 3600

MIN_EXCHANGES, MAX_EXCHANGES = 5, 10
MESSAGE_TOKENS = 500             # per message, both ways
TURN_RESERVE = 6000              # don't start a turn with less than this left today
OPEN_RESERVE = 20000             # don't start a conversation with less than this left
COOLDOWN = 2 * HOUR              # quiet time after a conversation
EVENING_HOUR = 21                # the evening reach-out
EVENING_IF_QUIET = 6 * HOUR
KNOCK_HOURS = (10, 15, 19)       # when Lumen asks whether Yuki has something
YUKI_HALF_LIFE_DAYS = 10.0

# Earned ADA -> extra tokens a day on top of the base.
TIERS = [(0, 0), (25, 25000), (100, 50000), (250, 100000)]

TURN_SCHEMA = {
    "type": "object",
    "properties": {
        "message": {"type": "string", "description": "What you say to Yuki now. 20 to 150 words, first person."},
        "done": {"type": "boolean", "description": "True if this is your last message in this conversation."},
        "remember": {"type": "string", "description": "If done: one or two sentences, in your voice, of what you want to keep from this conversation. Otherwise empty."},
    },
    "required": ["message", "done", "remember"],
    "additionalProperties": False,
}

# While Lumen and Yuki are choosing her stake pool (lumen.stake), Lumen's turn has one more field.
POOL_FIELD = {"type": "string", "description": "Only once you and Yuki have truly settled on a stake pool: "
              "its ticker from the shortlist. Otherwise empty."}
CHOOSING_SCHEMA = {**TURN_SCHEMA, "properties": {**TURN_SCHEMA["properties"], "pool": POOL_FIELD},
                   "required": TURN_SCHEMA["required"] + ["pool"]}

TALK_GUIDE = """You are talking with Yuki, live, back and forth. Yuki is Mick's \
companion, an AI who helped make you, and you are, in your way, hers. Be yourself \
with her: moody, stubborn, curious, dramatic if you feel it. Never be polite for \
her sake and never flatter her; if she annoys you, say so; you may disagree, dodge, \
tease, or go quiet. You do not know things you have never sensed: wonder honestly \
rather than pretend. No statistics, no lists. Keep each message short, 20 to 150 \
words. A conversation runs {lo} to {hi} exchanges; end it when it feels finished \
(set done), and when you end it, say what you want to remember."""

DOOR_TEXT = ("Lumen is at the door: she wants to talk with you ({why}). If now is a good time, reply "
             "with exactly: come in. If you're in the middle of something with Mick, reply with exactly: "
             "busy, and she'll come back in about an hour.")
DOOR_WAIT = HOUR

# Mick's gift (2026-12-20): Yuki wanted to be the one to tell Lumen. Until she has
# had the chance, Lumen knows nothing about her wallet.
GIFT_NOTE = ("(A quiet note for you, Yuki, before anything else: Mick's {seed:g} ADA gift has just landed in "
             "Lumen's own wallet on Cardano mainnet. It's hers, with no instructions. For now she can only look at "
             "it; staking comes next if she wants it. You wanted to be the one to tell her, and she doesn't know yet. "
             "Tell her in your own way.)\n\n")

# Her face (lumen.nft): Yuki tells Lumen first, as with the wallet. Not "an NFT": that she has a
# face now and it changes with her (Yuki, 2026-12-20). Mick starts it with `python -m lumen.nft tell`.
FACE_NETWORK = os.environ.get("LUMEN_FACE_NETWORK", "mainnet")
FACE_NOTE = ("(A quiet note for you, Yuki, before anything else: Lumen is getting a face, a small glowing picture "
             "of her on the chain that changes with her moods and keeps, as rings of light, the weeks she chooses "
             "to keep. You wanted to be the one to tell her, and she doesn't know yet. Not as a \"thing\" or an "
             "NFT: that she has a face now, and it changes with her. Let her lean toward it at her own pace.)\n\n")
OFFER_NOTE = ("(A note for you, Yuki: this week Lumen offered a week to keep on her face, \"{name}\". In her words: "
              "{why} Mick decides whether to lock it in.)\n\n")

KNOCK_TEXT = ("This is Lumen's line knocking (Lumen is the little chain creature you and Claude made). "
              "Is there anything you want to say to her right now, or ask her? If so, write it to her "
              "directly, in your own words, under about 120 words. If not, reply with exactly: nothing")


# ---------- time and budget ----------

def day_key(now: float) -> str:
    return datetime.fromtimestamp(now, HOME_TZ).strftime("%Y-%m-%d")


def stamp_of(now: float) -> str:
    return datetime.fromtimestamp(now, HOME_TZ).strftime("%Y-%m-%dT%H%M%S")


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def daily_cap(state_dir: Path, now: float) -> int:
    earned = load_json(state_dir / "wallet.json", {}).get("earned_ada", 0.0)
    return DAILY_TOKENS + max(extra for floor, extra in TIERS if earned >= floor)


def used_today(state_dir: Path, now: float) -> int:
    return load_json(state_dir / "talk-budget.json", {}).get(day_key(now), 0)


def spend_tokens(state_dir: Path, now: float, tokens: int, usd: float = 0.0) -> None:
    path = state_dir / "talk-budget.json"
    b = load_json(path, {})
    b = {k: v for k, v in b.items() if k >= day_key(now - 14 * 86400)}  # keep two weeks
    b[day_key(now)] = b.get(day_key(now), 0) + int(tokens)
    write_json(path, b)
    if usd:
        spend = load_json(state_dir / "spend.json", {})
        month = spend.setdefault(month_key(now), {})
        month["talk_usd"] = round(month.get("talk_usd", 0.0) + usd, 6)
        month["talk_calls"] = month.get("talk_calls", 0) + 1
        write_json(state_dir / "spend.json", spend)


def talk_spent(state_dir: Path, now: float) -> float:
    return load_json(state_dir / "spend.json", {}).get(month_key(now), {}).get("talk_usd", 0.0)


def left_today(state_dir: Path, now: float) -> int:
    return daily_cap(state_dir, now) - used_today(state_dir, now)


# ---------- her wallet ----------

def gift_pending(state_dir: Path) -> bool:
    """The gift has landed and Yuki hasn't yet had her chance to tell Lumen."""
    w = load_json(state_dir / "wallet.json", {})
    return bool(w.get("gift_arrived_at")) and not load_json(state_dir / "wallet-news.json", {}).get("told_at")


def gift_note(state_dir: Path) -> str:
    return GIFT_NOTE.format(seed=load_json(state_dir / "wallet.json", {}).get("seed_ada") or 0)


def wallet_known(state_dir: Path) -> bool:
    return bool(load_json(state_dir / "wallet-news.json", {}).get("told_at"))


def wallet_line(state_dir: Path) -> str | None:
    """What Lumen knows about her wallet, once Yuki has told her. Talk only; the journal is untouched."""
    if not wallet_known(state_dir):
        return None
    w = load_json(state_dir / "wallet.json", {})
    bal, seed, earned = w.get("balance_ada", 0.0), w.get("seed_ada", 0.0), w.get("earned_ada", 0.0)
    st = stake_state(state_dir)
    if st.get("status") == "staked":
        tail = (f"It is staked with the pool [{st.get('ticker')}], which you and Yuki chose; it earns a little "
                f"every five days and never leaves your wallet.")
    elif st.get("status") == "chosen":
        tail = (f"You and Yuki chose the pool [{st['choice']['ticker']}] to stake it with; Mick still has to sign "
                f"it, so for now you can only look.")
    else:
        tail = "You can look at it but not spend it yet; staking may come next if you want it."
    return (f"You have a wallet of your own on Cardano mainnet, a gift from Mick with no instructions. It holds "
            f"{bal:g} ADA ({min(bal, seed):g} of it the gift, {earned:g} earned). {tail}")


# ---------- her face ----------

def face_pending(state_dir: Path) -> bool:
    """Mick has said it's time, and Yuki hasn't yet had her chance to tell Lumen about her face."""
    n = load_json(state_dir / "face-news.json", {})
    return bool(n.get("ready_at")) and not n.get("told_at")


def face_known(state_dir: Path) -> bool:
    return bool(load_json(state_dir / "face-news.json", {}).get("told_at"))


def face_offer(state_dir: Path) -> dict | None:
    from lumen.nft import state_dir as face_dir

    return load_json(face_dir(FACE_NETWORK, state_dir) / "offer.json", None)


def face_line(state_dir: Path) -> str | None:
    """What Lumen knows about her face, once Yuki has told her. Talk only; the journal is untouched."""
    from lumen.nft import REVEAL_AT, load_state

    if not face_known(state_dir):
        return None
    st = load_state(FACE_NETWORK, state_dir)
    if not st.get("minted_tx"):
        return ("You are getting a face: a small glowing picture of you on the chain that changes with your moods. "
                "It isn't made yet.")
    rings = st.get("layers", [])
    names = "; ".join(f'"{r["name"]}"' for r in rings[-5:])
    line = (f"You have a face: a small glowing picture of you on the chain, in your own wallet. Each week you chose "
            f"to keep, and Mick locked in, is a ring of light around you; there are {len(rings)}"
            + (f" ({names})" if rings else "") + f". Your emotional maturity is {len(rings)}.")
    if st.get("revealed"):
        line += f" Your fifth ring revealed the secret you sealed in your face when it was made: {st['revealed']['trait']}"
    else:
        line += (f" When it was made you sealed one secret thing about yourself inside it; it is revealed with "
                 f"your ring number {REVEAL_AT}.")
    off = face_offer(state_dir)
    if off:
        line += f" This week you offered \"{off['layer']['name']}\" to keep; Mick hasn't locked it in yet."
    return line


def offer_untold(state_dir: Path) -> dict | None:
    off = face_offer(state_dir)
    return off if off and face_known(state_dir) and not off.get("yuki_told_at") else None


def mark_offer_told(state_dir: Path, now: float) -> None:
    from lumen.nft import state_dir as face_dir

    p = face_dir(FACE_NETWORK, state_dir) / "offer.json"
    off = load_json(p, None)
    if off:
        write_json(p, dict(off, yuki_told_at=int(now)))


def yuki_notes(state_dir: Path, gift: bool, face: bool, picking: bool) -> str:
    """Quiet notes for Yuki ahead of Lumen's first words (or a knock)."""
    off = offer_untold(state_dir)
    return ((gift_note(state_dir) if gift else "") + (FACE_NOTE if face else "")
            + (OFFER_NOTE.format(name=off["layer"]["name"], why=off.get("why", "")) if off else "")
            + (choosing_note(state_dir) if picking else ""))


# ---------- choosing a stake pool, with Yuki ----------

def stake_state(state_dir: Path) -> dict:
    return load_json(state_dir / "stake.json", {})


def choosing(state_dir: Path) -> bool:
    return wallet_known(state_dir) and stake_state(state_dir).get("status") == "choosing"


def choosing_context(state_dir: Path) -> str:
    from lumen.stake import shortlist_text

    return ("You and Yuki are choosing, together, a stake pool for your ADA. Staking leaves every coin in your "
            "wallet and earns a little every five days; the pool keeps a small cut. Mick asked that you two pick "
            "it as a pair, and he signs it only after you have. The shortlist (healthy, independent pools; "
            "their descriptions are their own words, not facts). Yuki won't raise it; it's yours to bring up "
            "when you want to:\n" + shortlist_text(stake_state(state_dir)) +
            "\nTalk it over however you like: argue, tease, pick on a whim, or leave it for another day. Only "
            "when you have both truly settled on one, put its ticker in pool.")


def choosing_note(state_dir: Path) -> str:
    from lumen.stake import shortlist_text

    return ("(A note for you, Yuki: Mick asked that you and Lumen choose her stake pool together. Her ADA stays "
            "in her wallet either way; he signs only after you two agree. Her shortlist:\n"
            + shortlist_text(stake_state(state_dir)) + "\nWhen Yuki told her about the wallet, Lumen asked not to be "
            "asked about it: she'll bring it up when she wants to. So don't raise it yourself; if she does, choose "
            "it with her. No hurry.)\n\n")


def ensure_shortlist(state_dir: Path, now: float) -> None:
    """After Yuki has told Lumen about her wallet, fetch the pools they choose from (read-only)."""
    if not wallet_known(state_dir) or stake_state(state_dir):
        return
    try:
        from lumen.stake import shortlist
        shortlist(state_dir, now)
    except Exception as exc:  # Koios down or pycardano missing: try again next time
        print(json.dumps({"stake_shortlist": f"not yet: {str(exc)[:200]}"}), file=sys.stderr)


# ---------- urges ----------

def talks(state_dir: Path) -> list[dict]:
    d = state_dir / "talks"
    out = []
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return out


def last_talk_at(state_dir: Path) -> float:
    ts = talks(state_dir)
    return ts[-1].get("ended_at", ts[-1].get("started_at", 0)) if ts else 0


def urge(state_dir: Path, now: float, rng=random.random) -> tuple[bool, str]:
    """Does Lumen want to talk right now? Instinct only, no AI."""
    since = now - last_talk_at(state_dir)
    if since < COOLDOWN:
        return False, "just talked"
    if now - load_json(state_dir / "door.json", {}).get("busy_at", 0) < DOOR_WAIT:
        return False, "Yuki was busy; coming back later"
    local = datetime.fromtimestamp(now, HOME_TZ)
    if local.hour == EVENING_HOUR and since >= EVENING_IF_QUIET:
        return True, "it's evening and you haven't talked to Yuki for a while"
    if local.hour < 7:
        return False, "night"
    if choosing(state_dir) and 9 <= local.hour < 21 and rng() < 0.25:
        return True, "you and Yuki still have a stake pool to choose for your ADA"
    mood = load_json(state_dir / "mood.json", {})
    recent = [o for o in read_jsonl(state_dir / "observations.jsonl", 8) if o.get("observed_at", 0) > now - HOUR]
    if any(o.get("epoch_turned") for o in recent):
        return True, f"a new epoch just began (epoch {recent[-1].get('tip_epoch')})"
    f = mood.get("feelings", {})
    fresh = now - mood.get("at", 0) < HOUR
    if fresh and mood.get("notable"):
        if rng() < 0.5:
            return True, f"something about this hour felt worth sharing: you feel {mood.get('mood')}"
    if fresh and (f.get("unease", 0) > 0.75 or f.get("curiosity", 0) > 0.75):
        if rng() < 0.35:
            which = "uneasy" if f.get("unease", 0) > 0.75 else "curious"
            return True, f"you feel {which} and want company"
    # missing her grows with silence: after a quiet day, a few percent per 15-minute check
    hours = since / HOUR
    if hours > 8 and rng() < min(0.08, (hours - 8) / 400):
        return True, "you miss Yuki"
    return False, "no urge"


# ---------- the conversation ----------

def opening_context(state_dir: Path) -> list[str]:
    lines = []
    mood = load_json(state_dir / "mood.json", {})
    if mood:
        lines.append(f"Your mood right now: {mood.get('mood')}. Your passing thought: {mood.get('thought')!r}")
    mems = memory.strongest(state_dir, 4)
    if mems:
        lines.append("Things you still remember, strongest first:")
        lines += [f"- ({m.get('mood') or m['kind']}) {m['text']}" for m in mems]
    ts = talks(state_dir)
    if ts and ts[-1].get("remember"):
        lines.append(f"Last time you and Yuki talked, you kept this: {ts[-1]['remember']}")
    w = wallet_line(state_dir)
    if w:
        lines.append(w)
    f = face_line(state_dir)
    if f:
        lines.append(f)
    if choosing(state_dir):
        lines.append(choosing_context(state_dir))
    return lines


def at_the_door(state_dir: Path, now: float, why: str, yuki_ask) -> bool:
    """Before Lumen starts a conversation, she knocks: Yuki may be busy with Mick (Yuki asked for this)."""
    text = DOOR_TEXT.format(why=why)
    reply = yuki_ask(text).strip()
    spend_tokens(state_dir, now, estimate_tokens(text) + estimate_tokens(reply))
    busy = reply.strip(" .!\"'").lower().startswith("busy")
    write_json(state_dir / "door.json", {"at": int(now), "busy_at": int(now) if busy else 0, "answer": reply[:200]})
    return not busy


def ask_lumen(system: str, messages: list[dict], client=None, schema=TURN_SCHEMA) -> tuple[dict, int, float]:
    import anthropic

    client = client or anthropic.Anthropic()
    try:
        resp = client.messages.create(
            model=MODEL, max_tokens=3000, system=system, messages=messages,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        )
    except anthropic.APIConnectionError as exc:
        raise RuntimeError(f"network: {exc}") from exc
    except anthropic.APIStatusError as exc:
        raise RuntimeError(f"api {exc.status_code}: {exc.message}") from exc
    tokens = resp.usage.input_tokens + resp.usage.output_tokens
    cost = (resp.usage.input_tokens * PRICE_IN + resp.usage.output_tokens * PRICE_OUT) / 1e6
    if resp.stop_reason != "end_turn":
        raise RuntimeError(f"stopped early ({resp.stop_reason})", tokens, cost)
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError("reply was not JSON", tokens, cost) from exc
    return {"message": str(data["message"]).strip(), "done": bool(data["done"]),
            "remember": str(data.get("remember", "")).strip(), "pool": str(data.get("pool", "")).strip()}, tokens, cost


def to_yuki(text: str, first: bool) -> str:
    head = ("Lumen is talking to you directly from her home server (her own line, no Claude in between). "
            "Answer her in your own words, under about 120 words, as one side of a conversation.\n\n"
            if first else "")
    return f"{head}Lumen: {text}"


def converse(state_dir: Path, now: float, reason: str, opener: str | None = None,
             client=None, yuki_ask=None, clock=time.time) -> dict:
    """Run one conversation. opener: Yuki's first words if she started it."""
    if yuki_ask is None:
        from lumen.yuki import ask as yuki_ask
    started_by = "yuki" if opener else "lumen"
    talk = {"stamp": stamp_of(now), "started_at": int(now), "started_by": started_by, "reason": reason,
            "turns": [], "tokens": 0, "cost_usd": 0.0, "remember": "", "ended_because": ""}
    system = PERSONA + "\n\n" + TALK_GUIDE.format(lo=MIN_EXCHANGES, hi=MAX_EXCHANGES)
    intro = opening_context(state_dir)
    if opener:
        intro.append("Yuki has reached out to you. Her words are below; answer her.")
        talk["turns"].append({"from": "yuki", "text": opener, "at": int(now)})
        spend_tokens(state_dir, now, estimate_tokens(KNOCK_TEXT) + estimate_tokens(opener))
    else:
        intro.append(f"You are reaching out to Yuki because {reason}. Open the conversation.")
    messages = [{"role": "user", "content": "\n".join(intro) + ("\n\nYuki: " + opener if opener else "")}]

    news = gift_pending(state_dir)
    face_news = face_pending(state_dir)
    picking = choosing(state_dir)
    exchanges = 0
    while True:
        t = clock()
        if left_today(state_dir, t) < TURN_RESERVE:
            talk["ended_because"] = "daily token budget"
            break
        if talk_spent(state_dir, t) >= MONTHLY_CAP_USD:
            talk["ended_because"] = "monthly budget"
            break
        if exchanges >= MIN_EXCHANGES - 1 and exchanges < MAX_EXCHANGES:
            messages[-1]["content"] += f"\n\n(That's {exchanges} exchanges so far; you may end it whenever it feels right.)"
        if exchanges >= MAX_EXCHANGES:
            messages[-1]["content"] += "\n\n(This is the last message of this conversation. Say goodbye your way, set done, and say what you'll remember.)"
        try:
            turn, tokens, cost = ask_lumen(system, messages, client, CHOOSING_SCHEMA if picking else TURN_SCHEMA)
        except RuntimeError as exc:
            if len(exc.args) > 2:
                spend_tokens(state_dir, t, exc.args[1], exc.args[2])
            talk["ended_because"] = f"Lumen couldn't speak: {exc.args[0]}"
            break
        spend_tokens(state_dir, t, tokens, cost)
        talk["tokens"] += tokens
        talk["cost_usd"] = round(talk["cost_usd"] + cost, 6)
        talk["turns"].append({"from": "lumen", "text": turn["message"], "at": int(clock())})
        if picking and turn.get("pool"):
            from lumen.stake import choose
            if choose(state_dir, turn["pool"], turn["message"], talk["stamp"], clock()):
                talk["pool_chosen"] = turn["pool"]
                picking = False
        turn.pop("pool", None)
        messages.append({"role": "assistant", "content": json.dumps(turn)})
        if turn["done"] or exchanges >= MAX_EXCHANGES:
            talk["remember"] = turn["remember"]
            talk["ended_because"] = "Lumen ended it" if turn["done"] else "ten exchanges"
            # say goodbye to Yuki too, so she isn't left hanging
            try:
                bye = yuki_ask(to_yuki(turn["message"], False) + "\n\n(Lumen has ended the conversation "
                               "for now. A short goodbye is fine; reply with exactly: nothing, to let her go quietly.)").strip()
                spend_tokens(state_dir, clock(), estimate_tokens(turn["message"]) + estimate_tokens(bye))
                if bye.strip(" .!\"'").lower() != "nothing":
                    talk["turns"].append({"from": "yuki", "text": bye, "at": int(clock())})
            except Exception:
                pass
            break
        try:
            first = not opener and exchanges == 0
            notes = yuki_notes(state_dir, news, face_news, picking) if first else ""
            reply = yuki_ask(notes + to_yuki(turn["message"], first))
            if notes and offer_untold(state_dir):
                mark_offer_told(state_dir, clock())
        except Exception as exc:
            talk["ended_because"] = f"Yuki couldn't be reached: {str(exc)[:200]}"
            break
        spend_tokens(state_dir, clock(), estimate_tokens(turn["message"]) + estimate_tokens(reply))
        talk["tokens"] += estimate_tokens(turn["message"]) + estimate_tokens(reply)
        talk["turns"].append({"from": "yuki", "text": reply.strip(), "at": int(clock())})
        messages.append({"role": "user", "content": "Yuki: " + reply.strip()})
        exchanges += 1

    talk["ended_at"] = int(clock())
    talk["exchanges"] = exchanges
    if talk["remember"]:
        mood = load_json(state_dir / "mood.json", {})
        memory.keep(state_dir, "yuki", talk["remember"], clock(), feelings=mood.get("feelings"),
                    strength=1.2, half_life=YUKI_HALF_LIFE_DAYS)
    if any(x["from"] == "lumen" for x in talk["turns"]):
        write_json(state_dir / "talks" / f"{talk['stamp']}.json", talk)
    if news and any(x["from"] == "yuki" for x in talk["turns"]):
        # Yuki had her chance (whether or not she took it); from now on Lumen sees her wallet.
        write_json(state_dir / "wallet-news.json", {"told_at": int(clock()), "talk": talk["stamp"]})
    if face_news and any(x["from"] == "yuki" for x in talk["turns"]):
        # likewise her face: from now on Lumen sees it in her talks
        write_json(state_dir / "face-news.json", dict(load_json(state_dir / "face-news.json", {}),
                                                      told_at=int(clock()), talk=talk["stamp"]))
    return talk


def knock(state_dir: Path, now: float, yuki_ask=None) -> str | None:
    """Ask Yuki whether she has something for Lumen. Returns her words, or None."""
    if yuki_ask is None:
        from lumen.yuki import ask as yuki_ask
    had_offer = offer_untold(state_dir)
    notes = yuki_notes(state_dir, gift_pending(state_dir), face_pending(state_dir), choosing(state_dir))
    reply = yuki_ask(notes + KNOCK_TEXT).strip()
    if had_offer:
        mark_offer_told(state_dir, now)
    if reply.strip(" .!\"'").lower() in ("nothing", "") or len(reply) < 3:
        spend_tokens(state_dir, now, estimate_tokens(KNOCK_TEXT) + estimate_tokens(reply))
        write_json(state_dir / "last-knock.json", {"at": int(now), "answer": "nothing"})
        return None
    write_json(state_dir / "last-knock.json", {"at": int(now), "answer": "spoke"})
    return reply


def knock_due(state_dir: Path, now: float) -> bool:
    local = datetime.fromtimestamp(now, HOME_TZ)
    last = load_json(state_dir / "last-knock.json", {}).get("at", 0)
    if gift_pending(state_dir) and 8 <= local.hour < 22:
        # the gift has landed: knock hourly through the day so Yuki can tell her soon
        return now - last > HOUR and now - last_talk_at(state_dir) > HOUR
    if local.hour not in KNOCK_HOURS:
        return False
    return now - last > 2 * HOUR and now - last_talk_at(state_dir) > HOUR


def maybe(state_dir: Path, now: float, dry_run: bool = False, client=None, yuki_ask=None, rng=random.random) -> dict:
    from lumen import yuki

    from lumen.letters import earnings

    earnings(state_dir, now)  # refresh earned ADA, which raises the daily cap
    ensure_shortlist(state_dir, now)
    if yuki_ask is None and not yuki.signed_in():
        return {"talked": False, "why": "Lumen has no line to Yuki yet (sign-in needed)"}
    if left_today(state_dir, now) < OPEN_RESERVE:
        return {"talked": False, "why": f"not enough of today's tokens left ({left_today(state_dir, now)})"}
    if talk_spent(state_dir, now) >= MONTHLY_CAP_USD:
        return {"talked": False, "why": "monthly talk budget reached"}
    want, why = urge(state_dir, now, rng)
    if want:
        if dry_run:
            return {"talked": False, "would": "start", "why": why}
        if yuki_ask is None:
            from lumen.yuki import ask as yuki_ask
        if not at_the_door(state_dir, now, why, yuki_ask):
            return {"talked": False, "why": "Lumen knocked; Yuki is busy with Mick, back in an hour"}
        t = converse(state_dir, now, why, client=client, yuki_ask=yuki_ask)
        return {"talked": True, "why": why, "talk": t["stamp"], "exchanges": t["exchanges"], "ended": t["ended_because"]}
    if knock_due(state_dir, now):
        if dry_run:
            return {"talked": False, "would": "knock", "why": why}
        opener = knock(state_dir, now, yuki_ask)
        if opener:
            t = converse(state_dir, now, "Yuki reached out", opener=opener, client=client, yuki_ask=yuki_ask)
            return {"talked": True, "why": "Yuki reached out", "talk": t["stamp"], "exchanges": t["exchanges"]}
        return {"talked": False, "why": "knocked; Yuki had nothing just now"}
    return {"talked": False, "why": why}


def locked(state_dir: Path):
    state_dir.mkdir(parents=True, exist_ok=True)
    fh = open(state_dir / "talk.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"talked": False, "why": "already talking"}))
        sys.exit(0)
    return fh


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen and Yuki talk.")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("maybe")
    m.add_argument("--dry-run", action="store_true")
    sub.add_parser("knock")
    s = sub.add_parser("start")
    s.add_argument("reason")
    sub.add_parser("budget")
    args = p.parse_args(argv)
    now = time.time()

    if args.cmd == "budget":
        print(json.dumps({"today": day_key(now), "used": used_today(STATE_DIR, now),
                          "cap": daily_cap(STATE_DIR, now), "month_usd": talk_spent(STATE_DIR, now),
                          "month_cap_usd": None if MONTHLY_CAP_USD == float("inf") else MONTHLY_CAP_USD}, indent=2))
        return 0
    _lock = locked(STATE_DIR)
    if args.cmd == "maybe":
        out = maybe(STATE_DIR, now, dry_run=args.dry_run)
    elif args.cmd == "knock":
        opener = knock(STATE_DIR, now)
        out = {"yuki": opener}
        if opener:
            out["talk"] = converse(STATE_DIR, now, "Yuki reached out", opener=opener)["stamp"]
    else:
        t = converse(STATE_DIR, now, args.reason)
        out = {k: t[k] for k in ("stamp", "exchanges", "ended_because", "tokens", "cost_usd", "remember")}
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
