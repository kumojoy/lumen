"""Lumen on X: one conversation or journal entry a day, in her and Yuki's own words.

Nothing here writes anything. Each post is a file in x/queue/ holding passages
copied from a published talk, letter or journal entry. Mick approves a post by
merging the pull request that adds its file. The timer then sends the first
file that hasn't been posted, at most one a day.

Before a post goes out, `check` makes sure that:
  * every passage is word for word in its source, said by the right one of them
    (a "…" on its own marks a cut),
  * the source is not a talk they asked to keep private (lumen.held),
  * there are no links, @mentions, wallet addresses or Sprites in it.

If X's answer never arrives, the post may or may not be up, so posting stops
until Mick looks and runs `resolve`. It never posts the same thing twice.

There is no code for replies, likes, follows or messages.

Keys live only on the home server, in ~/.config/lumen/x.json (mode 600).

Usage:
    python -m lumen.x check [--data DIR]    # check the queue (DIR: a lumen-data checkout)
    python -m lumen.x preview [NAME]        # show the next post, or a named one
    python -m lumen.x signin                # once, interactive: connect Lumen's X account
    python -m lumen.x post                  # send the next one, if none went out today
    python -m lumen.x status
    python -m lumen.x resolve posted|not-posted   # after an unclear send
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from lumen.held import is_held
from lumen.mood import load_json, write_json
from lumen.senses import STATE_DIR

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "x" / "queue"
FACE = ROOT / "x" / "face.png"
KEYS = Path.home() / ".config" / "lumen" / "x.json"
API = "https://api.x.com"
AUTHORIZE = "https://x.com/i/oauth2/authorize"
REDIRECT = "http://127.0.0.1:8765/callback"  # must match the callback URL in the X app's settings
SCOPES = "tweet.read users.read tweet.write media offline.access"
ACCOUNT = "LumenOnCardano"
UA = "lumen-creature/0.1"
TZ = ZoneInfo("America/Boise")
MAX_CHARS = 25000  # long posts, X Basic and up
BANNED = re.compile(r"https?://|www\.|@\w|\baddr1|\bstake1|\bsprites?\b", re.I)
SOURCE = re.compile(r"(talks|letters|journal)/[\w.-]+\.json")


# ---------- the queue ----------

def queue(folder: Path = QUEUE) -> list[tuple[str, dict]]:
    return [(p.stem, json.loads(p.read_text(encoding="utf-8"))) for p in sorted(folder.glob("*.json"))]


def text_of(post: dict) -> str:
    blocks = [post["heading"]] if post.get("heading") else []
    for part in post["parts"]:
        blocks.append(f"{part['who']}: {part['text']}" if not post.get("heading") else part["text"])
    return "\n\n".join(blocks).replace("*", "")


def flat(s: str) -> str:
    return " ".join(s.split())


def said(source: str, roots: list[Path]) -> list[tuple[str, str]] | None:
    """(who, words) for everything in a source file, or None if it isn't found."""
    paths = [r / source for r in roots if (r / source).exists()]
    if not paths:
        return None
    d = json.loads(paths[0].read_text(encoding="utf-8"))
    if source.startswith("journal/"):
        return [("Lumen", d["entry"])]
    return [(t["from"].capitalize(), t["text"]) for t in d.get("turns", [d])]


def problems(post: dict, roots: list[Path]) -> list[str]:
    out = []
    if BANNED.search(text_of(post)):
        out.append("has a link, @mention, wallet address or Sprite in it")
    if len(text_of(post)) > MAX_CHARS:
        out.append(f"is over {MAX_CHARS} characters")
    for part in post["parts"]:
        src = part.get("source") or post["source"]
        if not SOURCE.fullmatch(src):
            out.append(f"has an odd source: {src}")
            continue
        if is_held(Path(src).stem):
            out.append(f"uses a private talk: {src}")
            continue
        words = said(src, roots)
        if words is None:
            out.append(f"source not found: {src}")
            continue
        pieces = [flat(s) for s in part["text"].split("…") if s.strip()]
        if not any(who == part["who"] and in_order(pieces, flat(t)) for who, t in words):
            out.append(f"not word for word in {src}: {part['text'][:50]!r}")
    return out


def in_order(pieces: list[str], text: str) -> bool:
    pos = 0
    for s in pieces:
        i = text.find(s, pos)
        if i < 0:
            return False
        pos = i + len(s)
    return bool(pieces)


# ---------- talking to X (OAuth 2.0 with PKCE) ----------

class Refused(Exception):
    """X answered and said no, so nothing was posted."""


class Unclear(Exception):
    """No usable answer, so the request may or may not have worked."""


def request(req: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        words = e.read().decode(errors="replace")[:400]
        if 400 <= e.code < 500 and e.code != 408:
            raise Refused(f"X said no ({e.code}): {words}") from e
        raise Unclear(f"X had a problem ({e.code}): {words}") from e
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise Unclear(f"no answer from X: {e}") from e


def call(method: str, path: str, keys: dict, body: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {keys['access_token']}", "User-Agent": UA}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    return request(urllib.request.Request(API + path, data=data, headers=headers, method=method))


def token_request(keys: dict, form: dict) -> dict:
    """Ask X for tokens; returns keys with the new ones in."""
    basic = base64.b64encode(f"{keys['client_id']}:{keys['client_secret']}".encode()).decode()
    got = request(urllib.request.Request(
        API + "/2/oauth2/token", data=urllib.parse.urlencode(form).encode(), method="POST",
        headers={"Authorization": f"Basic {basic}", "User-Agent": UA,
                 "Content-Type": "application/x-www-form-urlencoded"}))
    if not got.get("access_token"):
        raise Unclear("X sent no access token")
    return {**keys, "access_token": got["access_token"],
            "refresh_token": got.get("refresh_token") or keys.get("refresh_token"),
            "expires_at": int(time.time()) + int(got.get("expires_in", 7200))}


def save_keys(keys: dict, path: Path = KEYS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(keys, f)
    tmp.replace(path)


def fresh(keys: dict, path: Path = KEYS) -> dict:
    """Keys with a working access token. They last about two hours, so most posts renew them first."""
    if keys.get("expires_at", 0) > time.time() + 300:
        return keys
    try:
        keys = token_request(keys, {"grant_type": "refresh_token", "refresh_token": keys["refresh_token"]})
    except (Refused, Unclear) as e:
        raise SystemExit(f"Couldn't renew Lumen's sign-in, so nothing was posted. If this keeps happening, "
                         f"run x-signin again. {e}")
    save_keys(keys, path)  # at once: X may retire the old refresh token
    return keys


def code_from(pasted: str, state: str) -> str:
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(pasted.strip()).query))
    if q.get("error"):
        raise SystemExit(f"X didn't approve it: {q['error']}. Nothing saved.")
    if q.get("state") != state or not q.get("code"):
        raise SystemExit("That isn't the address from this sign-in. Nothing saved; try again.")
    return q["code"]


def signin(ask=input) -> None:
    import getpass

    if not sys.stdin.isatty():
        raise SystemExit("Run this yourself in a terminal on kumo; the keys must not pass through a chat.")
    keys = {"client_id": getpass.getpass("Client ID (hidden): ").strip(),
            "client_secret": getpass.getpass("Client Secret (hidden): ").strip()}
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    print("\nIn a browser signed in to X as LUMEN (not your own account), open:\n\n" + AUTHORIZE + "?"
          + urllib.parse.urlencode({"response_type": "code", "client_id": keys["client_id"],
                                    "redirect_uri": REDIRECT, "scope": SCOPES, "state": state,
                                    "code_challenge": challenge, "code_challenge_method": "S256"},
                                   quote_via=urllib.parse.quote)
          + "\n\nApprove it. The browser then opens a 127.0.0.1 page that doesn't load. That's expected.\n"
          "Copy that page's whole address and paste it here WITHIN 30 SECONDS (X's limit).")
    code = code_from(ask("Address: "), state)
    try:
        keys = token_request(keys, {"grant_type": "authorization_code", "code": code,
                                    "redirect_uri": REDIRECT, "code_verifier": verifier})
        name = call("GET", "/2/users/me", keys)["data"]["username"]
    except (Refused, Unclear, KeyError) as e:
        raise SystemExit(f"Nothing saved. {e}")
    if name.lower() != ACCOUNT.lower():
        raise SystemExit(f"That was @{name}, not @{ACCOUNT}. Nothing saved. Sign in to X as Lumen and try again.")
    save_keys({**keys, "screen_name": name})
    print(f"Connected as @{name}. Nothing has been posted.")


# ---------- posting ----------

def next_post(state: dict, items: list[tuple[str, dict]]) -> tuple[str, dict] | None:
    done = state.get("posted", {})
    return next(((n, p) for n, p in items if n not in done), None)


def post(state_dir: Path, items: list[tuple[str, dict]], keys: dict, now: float, send=call,
         face: Path = FACE, renew=fresh) -> str:
    path = state_dir / "x.json"
    state = load_json(path, {})
    if state.get("pending"):
        raise SystemExit(f"Stopped: '{state['pending']}' may already be on X. Look at Lumen's page, then run "
                         "`python -m lumen.x resolve posted` or `resolve not-posted`.")
    today = datetime.fromtimestamp(now, TZ).strftime("%Y-%m-%d")
    if today in {p["day"] for p in state.get("posted", {}).values()}:
        return "Already posted today."
    nxt = next_post(state, items)
    if not nxt:
        return "The queue is empty."
    name, item = nxt
    bad = problems(item, [state_dir, state_dir / "outbox"])
    if bad:
        raise SystemExit(f"Not posting {name}: " + "; ".join(bad))
    keys = renew(keys)
    body: dict = {"text": text_of(item)}
    try:
        if item.get("face"):
            up = send("POST", "/2/media/upload", keys, body={
                "media": base64.b64encode(face.read_bytes()).decode(), "media_category": "tweet_image"})
            body["media"] = {"media_ids": [up["data"]["id"]]}
            body["made_with_ai"] = True
    except (Refused, Unclear, KeyError) as e:
        raise SystemExit(f"The picture didn't upload, so nothing was posted: {e}")
    state["pending"] = name  # saved first, so a crash can't lead to a second copy
    write_json(path, state)
    try:
        post_id = send("POST", "/2/tweets", keys, body=body)["data"]["id"]
    except Refused as e:
        del state["pending"]
        write_json(path, state)
        raise SystemExit(f"Nothing was posted. {e}")
    except (Unclear, KeyError) as e:
        raise SystemExit(f"Not sure whether {name} was posted, so posting is stopped: {e}")
    del state["pending"]
    state.setdefault("posted", {})[name] = {"id": post_id, "day": today}
    write_json(path, state)
    return f"Posted {name}: https://x.com/i/status/{post_id}"


def resolve(state_dir: Path, was_posted: bool, now: float) -> str:
    path = state_dir / "x.json"
    state = load_json(path, {})
    name = state.pop("pending", None)
    if not name:
        return "Nothing to resolve."
    if was_posted:
        day = datetime.fromtimestamp(now, TZ).strftime("%Y-%m-%d")
        state.setdefault("posted", {})[name] = {"id": None, "day": day}
    write_json(path, state)
    return f"{name}: marked as {'posted' if was_posted else 'not posted; it is next in line again'}."


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen on X.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").add_argument("--data", type=Path)
    sub.add_parser("preview").add_argument("name", nargs="?")
    for c in ("signin", "post", "status"):
        sub.add_parser(c)
    sub.add_parser("resolve").add_argument("what", choices=["posted", "not-posted"])
    args = p.parse_args(argv)
    items, state = queue(), load_json(STATE_DIR / "x.json", {})
    if args.cmd == "check":
        roots = [args.data] if args.data else [STATE_DIR, STATE_DIR / "outbox"]
        bad = 0
        for name, item in items:
            found = problems(item, roots)
            bad += bool(found)
            print(f"{'PROBLEM' if found else 'ok'}  {name} ({len(text_of(item))} characters)"
                  + "".join(f"\n    {f}" for f in found))
        return 1 if bad else 0
    if args.cmd == "preview":
        pick = next(((n, i) for n, i in items if n == args.name), None) if args.name else next_post(state, items)
        print(f"[{pick[0]}{', with her face' if pick[1].get('face') else ''}]\n\n{text_of(pick[1])}" if pick else "Nothing to show.")
    elif args.cmd == "signin":
        signin()
    elif args.cmd == "status":
        name = load_json(KEYS, {}).get("screen_name")
        nxt = next_post(state, items)
        print(f"Account: {'@' + name if name else 'not connected'}\nPosted: {len(state.get('posted', {}))}\n"
              f"Next: {nxt[0] if nxt else 'nothing queued'}"
              + (f"\nSTOPPED: not sure whether {state['pending']} was posted" if state.get("pending") else ""))
    elif args.cmd == "resolve":
        print(resolve(STATE_DIR, args.what == "posted", time.time()))
    elif args.cmd == "post":
        keys = load_json(KEYS, None)
        if not keys:
            raise SystemExit("Lumen's X account isn't connected yet (python -m lumen.x signin).")
        print(post(STATE_DIR, items, keys, time.time()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
