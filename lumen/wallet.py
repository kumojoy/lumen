"""Lumen's own Cardano wallet (mainnet), view-only for now.

Mick gave Lumen a seed fund of her own (2026-12-20). Her wallet is made here,
on kumo, and its keys never leave kumo: not the repo, not the site, not chat.

What this version can do:
  * create  : make a fresh wallet (once). Saves the signing keys under
              ~/.config/lumen/wallet/ (only Mick's user can read them) and
              prints her address. Refuses if a wallet already exists.
              With --show-words it also shows the 24 recovery words once, on
              Mick's own terminal, so he can write them on paper. The words are
              never saved anywhere.
  * address : print her address.

What it cannot do: spend, stake or sign anything. There is no code for that.
Staking comes next, and only after Mick approves its design.

Her balance is read (read-only) by lumen.letters.earnings from mainnet Koios.

Usage:
    python -m lumen.wallet create [--show-words]
    python -m lumen.wallet address
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

WALLET_DIR = Path(os.environ.get("LUMEN_WALLET_DIR", Path.home() / ".config/lumen/wallet"))

# Standard Shelley wallet paths (CIP-1852), account 0, first address. The same
# 24 words restore this address in any ordinary Cardano wallet app.
PAYMENT_PATH = "m/1852'/1815'/0'/0/0"
STAKE_PATH = "m/1852'/1815'/0'/2/0"


def address(wallet_dir: Path = WALLET_DIR) -> str | None:
    p = wallet_dir / "address"
    return p.read_text(encoding="utf-8").strip() if p.exists() else None


def derive(mnemonic: str, mainnet: bool = True):
    """24 words -> (payment signing key, stake signing key, address string)."""
    from pycardano import (Address, HDWallet, Network, PaymentExtendedSigningKey,
                           StakeExtendedSigningKey)

    hd = HDWallet.from_mnemonic(mnemonic)
    pay = PaymentExtendedSigningKey.from_hdwallet(hd.derive_from_path(PAYMENT_PATH))
    stake = StakeExtendedSigningKey.from_hdwallet(hd.derive_from_path(STAKE_PATH))
    addr = Address(pay.to_verification_key().hash(), stake.to_verification_key().hash(),
                   Network.MAINNET if mainnet else Network.TESTNET)
    return pay, stake, str(addr)


def create(wallet_dir: Path = WALLET_DIR, show_words: bool = False, out=sys.stdout, mainnet: bool = True) -> str:
    from pycardano import HDWallet

    if (wallet_dir / "payment.skey").exists() or (wallet_dir / "address").exists():
        raise SystemExit(f"Lumen already has a wallet in {wallet_dir}; not making another.")
    if show_words and not (sys.stdin.isatty() and out.isatty()):
        raise SystemExit("--show-words only works in Mick's own terminal (not through a script or a remote session).")

    words = HDWallet.generate_mnemonic(strength=256)  # 24 words
    pay, stake, addr = derive(words, mainnet)

    old_umask = os.umask(0o077)
    try:
        wallet_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(wallet_dir, 0o700)
        pay.save(str(wallet_dir / "payment.skey"))
        stake.save(str(wallet_dir / "stake.skey"))
        pay.to_verification_key().save(str(wallet_dir / "payment.vkey"))
        stake.to_verification_key().save(str(wallet_dir / "stake.vkey"))
        (wallet_dir / "address").write_text(addr + "\n", encoding="utf-8")
    finally:
        os.umask(old_umask)
    for f in wallet_dir.iterdir():
        os.chmod(f, 0o600)

    if show_words:
        show_once(words, out)
    del words
    return addr


def show_once(words: str, out) -> None:
    """Show the recovery words on a clean screen, then wipe the screen."""
    w = words.split()
    out.write("\033[?1049h\033[H\033[2J")  # alternate screen, so they don't stay in scrollback
    out.write("Lumen's recovery words. Write them on paper, in order. They are shown once and saved nowhere.\n")
    out.write("Anyone with these words can take her ADA. Don't photograph or type them anywhere.\n\n")
    for i in range(0, 24, 4):
        out.write("   ".join(f"{n + 1:2}. {w[n]:<10}" for n in range(i, i + 4)) + "\n")
    out.write("\nPress Enter when you've written them down.")
    out.flush()
    input()
    out.write("\033[2J\033[?1049l")
    out.flush()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen's own wallet (view-only).")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--show-words", action="store_true", help="show the 24 recovery words once, for paper backup")
    sub.add_parser("address")
    args = p.parse_args(argv)
    if args.cmd == "create":
        addr = create(show_words=args.show_words)
        print(f"Lumen's wallet is made. Her address (safe to share, send her ADA here):\n{addr}")
    else:
        addr = address()
        if not addr:
            print("Lumen has no wallet yet (python -m lumen.wallet create)")
            return 1
        print(addr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
