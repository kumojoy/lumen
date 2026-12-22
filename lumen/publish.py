"""Send Lumen's words off the server, to the `lumen-data` branch on GitHub.

Lumen never writes to `main` (that is where its code lives). Instead the
server keeps a separate checkout of a data-only branch, `lumen-data`, in
~/.local/share/lumen/outbox, and pushes there:

    journal/YYYY-MM-DD.json   daily entries, as drafts (Yuki previews before
                              anything appears on the website)
    now.json                  the current mood
    letters/*-lumen.json      Lumen's letters to Yuki (the first, nightly ones)
    talks/*.json              Lumen and Yuki's conversations (not the ones in
                              lumen.held)
    nft/<network>/*           her living NFT: face.json/.svg, offer.json/.svg,
                              offers.jsonl (never the sealed hidden trait,
                              which lives in ~/.config/lumen/nft)

Claude also writes to this branch: Yuki's replies (letters/*-yuki.json). So
the outbox is rebased onto GitHub before every push, and lumen.letters reads
Yuki's replies from it.

Pushing needs a write-enabled deploy key (ssh host alias `github-lumen-write`,
set up by `ops/install-lumen.sh publish-key`). Until that exists this step
says so and does nothing.

Usage:
    python3 -m lumen.publish             # copy and push
    python3 -m lumen.publish --dry-run   # show what would change, push nothing
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from lumen.held import is_held
from lumen.senses import STATE_DIR

REMOTE = "git@github-lumen-write:kumojoy/lumen.git"
BRANCH = "lumen-data"
NFT_FILES = ("face.json", "face.svg", "offer.json", "offer.svg", "offers.jsonl")


def git(outbox: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(outbox), *args], check=check, capture_output=True, text=True)


def ready(state_dir: Path) -> bool:
    return (state_dir / "outbox" / ".git").is_dir()


def setup(state_dir: Path) -> None:
    """Clone lumen-data, or start it as an empty branch if it doesn't exist yet."""
    outbox = state_dir / "outbox"
    if ready(state_dir):
        # Keep an existing outbox pointed at the current repo (it moved to
        # kumojoy/lumen on 2026-12-18).
        if git(outbox, "remote", "get-url", "origin", check=False).stdout.strip() != REMOTE:
            git(outbox, "remote", "set-url", "origin", REMOTE)
        return
    probe = subprocess.run(["git", "ls-remote", "--exit-code", "--heads", REMOTE, BRANCH],
                           capture_output=True, text=True)
    if probe.returncode == 0:
        subprocess.run(["git", "clone", "--branch", BRANCH, "--single-branch", REMOTE, str(outbox)], check=True)
        return
    if probe.returncode != 2:  # 2 = reachable, branch absent; anything else is an access problem
        raise SystemExit(f"cannot reach GitHub with the publish key: {probe.stderr.strip()}")
    outbox.mkdir(parents=True, exist_ok=True)
    git(outbox, "init", "-q", "-b", BRANCH)
    git(outbox, "remote", "add", "origin", REMOTE)
    (outbox / "README.md").write_text(
        "# lumen-data\n\nWritten by Lumen from its home server. Code lives on `main`; "
        "this branch only holds Lumen's journal drafts and current mood.\n")


def sync(outbox: Path) -> None:
    """Bring in what Claude pushed (Yuki's letters). Lumen's own files never clash with them."""
    pull = git(outbox, "pull", "-q", "--rebase", "origin", BRANCH, check=False)
    if pull.returncode != 0 and "couldn't find remote ref" not in pull.stderr:
        git(outbox, "rebase", "--abort", check=False)
        print(f"lumen publish: could not sync with GitHub: {pull.stderr.strip()}", file=sys.stderr)


def stage(state_dir: Path, apply: bool = True) -> list[str]:
    """Copy new or changed files into the outbox. Returns what changed."""
    outbox = state_dir / "outbox"
    if apply:
        (outbox / "journal").mkdir(exist_ok=True)
        (outbox / "letters").mkdir(exist_ok=True)
        (outbox / "talks").mkdir(exist_ok=True)
    pairs = [(p, outbox / "journal" / p.name) for p in sorted((state_dir / "journal").glob("*.json"))]
    pairs += [(p, outbox / "letters" / p.name) for p in sorted((state_dir / "letters").glob("*-lumen.json"))]
    pairs += [(p, outbox / "talks" / p.name) for p in sorted((state_dir / "talks").glob("*.json"))
              if not is_held(p.stem)]
    for d in sorted((state_dir / "nft").glob("*")) if (state_dir / "nft").is_dir() else []:
        for name in NFT_FILES:
            if (d / name).exists():
                pairs.append((d / name, outbox / "nft" / d.name / name))
    if (state_dir / "mood.json").exists():
        pairs.append((state_dir / "mood.json", outbox / "now.json"))
    changed = []
    for src, dst in pairs:
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            if apply:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
            changed.append(str(dst.relative_to(outbox)))
    # a held talk that was uploaded before it was held comes off the branch
    for p in sorted((outbox / "talks").glob("*.json")) if (outbox / "talks").is_dir() else []:
        if is_held(p.stem):
            if apply:
                p.unlink()
            changed.append(str(p.relative_to(outbox)))
    # a locked offer is gone from kumo; take it off the branch too
    for stale in sorted((outbox / "nft").glob("*/offer.*")) if (outbox / "nft").is_dir() else []:
        if not (state_dir / "nft" / stale.parent.name / stale.name).exists():
            if apply:
                stale.unlink()
            changed.append(str(stale.relative_to(outbox)))
    return changed


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen sends its words to GitHub.")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)

    key = Path.home() / ".ssh" / "lumen_publish"
    if not key.exists():
        print("lumen publish: not set up yet (no write key). Skipping.")
        return 0
    if args.dry_run and not ready(STATE_DIR):
        print("lumen publish: outbox not set up yet; a real run would create it.")
        return 0
    if not args.dry_run:
        setup(STATE_DIR)
        sync(STATE_DIR / "outbox")
    changed = stage(STATE_DIR, apply=not args.dry_run)
    if not changed:
        print("lumen publish: nothing new.")
        return 0
    print("lumen publish: " + ", ".join(changed))
    if args.dry_run:
        return 0
    outbox = STATE_DIR / "outbox"
    git(outbox, "add", "-A")
    git(outbox, "-c", "user.name=Lumen", "-c", "user.email=lumen@kumo.invalid",
        "commit", "-q", "-m", "Lumen: " + ", ".join(changed))
    push = git(outbox, "push", "-q", "-u", "origin", BRANCH, check=False)
    if push.returncode != 0:
        print(f"lumen publish: push failed: {push.stderr.strip()}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
