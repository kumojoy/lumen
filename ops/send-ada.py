"""Send ADA from one of Mick's own key-file wallets on kumo (CNTools / cardano-cli
style) to an address, without a cardano node. Mick runs this himself.

Built for one job: Mick's 50 ADA gift to Lumen (2026-12-20). It is not part of
Lumen, and Lumen never runs it.

  * Reads the sender's payment.skey (or CNTools' encrypted payment.skey.gpg,
    decrypted in memory only) from the wallet folder you name, never copies or
    prints it, and checks it really owns the sender address.
  * Uses only plain-ADA coins from the sender (coins carrying tokens are left
    alone), so tokens can't be swept by accident.
  * Gets coins, fees and the current slot from mainnet Koios (free, public).
  * Shows exactly what will happen and sends only after you type: yes

Usage (on kumo, from ~/lumen):
    ~/.local/share/lumen/venv/bin/python ops/send-ada.py --wallet <wallet folder> [--ada 50] [--to <addr>]

--to defaults to Lumen's own address (~/.config/lumen/wallet/address).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

KOIOS = "https://api.koios.rest/api/v1"
UA = "lumen-send/0.1"
LOVELACE = 1_000_000
MIN_CHANGE = 1 * LOVELACE  # a plain-ADA output must hold about 1 ADA


def koios(path: str, body: dict | None = None, raw: bytes | None = None):
    headers = {"Accept": "application/json", "User-Agent": UA}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if raw is not None:
        data, headers["Content-Type"] = raw, "application/cbor"
    req = urllib.request.Request(KOIOS + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Koios said no ({e.code}): {e.read().decode()[:500]}")
    return json.loads(text) if text.strip().startswith(("[", "{")) else text.strip().strip('"')


def read_key_text(path: Path) -> str:
    """The key file's text. A CNTools-encrypted key (payment.skey.gpg) is decrypted
    in memory with your GPG password; nothing decrypted is written to disk."""
    if path.exists():
        return path.read_text()
    gpg = path.with_name(path.name + ".gpg")
    if not gpg.exists():
        raise SystemExit(f"No {path} or {gpg.name}")
    import getpass
    import subprocess

    pw = getpass.getpass(f"GPG password for {gpg.name}: ")
    r = subprocess.run(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase-fd", "0",
                        "--decrypt", str(gpg)], input=pw.encode(), capture_output=True)
    del pw
    if r.returncode != 0:
        raise SystemExit("Couldn't decrypt the key (wrong password?): " + r.stderr.decode()[-300:])
    return r.stdout.decode()


def load_signing_key(path: Path):
    from pycardano import PaymentExtendedSigningKey, PaymentSigningKey

    text = read_key_text(path)
    kind = json.loads(text)["type"]
    cls = PaymentExtendedSigningKey if "Extended" in kind else PaymentSigningKey
    return cls.from_json(text)


def sender_address(wallet: Path, vkey_hash) -> str:
    """The wallet's address that the key really controls (base.addr preferred)."""
    from pycardano import Address

    for name in ("base.addr", "payment.addr", "enterprise.addr"):
        f = wallet / name
        if f.exists():
            addr = f.read_text().strip()
            if Address.from_primitive(addr).payment_part == vkey_hash:
                return addr
    raise SystemExit("Couldn't find an address file in that folder that matches its payment.skey.")


def plain_ada_utxos(addr: str) -> list[dict]:
    rows = koios("/address_utxos", {"_addresses": [addr], "_extended": True})
    return [u for u in rows if not u.get("asset_list") and not u.get("inline_datum") and not u.get("reference_script")]


def build(utxos: list[dict], sender: str, to: str, amount: int, skey, params: dict, ttl: int):
    """Pick coins (largest first), work out the fee, sign. Pure apart from its inputs."""
    from pycardano import (Address, Transaction, TransactionBody, TransactionInput,
                           TransactionOutput, TransactionWitnessSet, VerificationKeyWitness)

    a, b = int(params["min_fee_a"]), int(params["min_fee_b"])
    coins = sorted(utxos, key=lambda u: int(u["value"]), reverse=True)
    vk = skey.to_verification_key()
    picked, total = [], 0
    for u in coins:
        picked.append(u)
        total += int(u["value"])
        fee = b
        for _ in range(5):  # fee depends on size, size barely on fee
            change = total - amount - fee
            if change < MIN_CHANGE:
                break
            body = TransactionBody(
                inputs=[TransactionInput.from_primitive([p["tx_hash"], int(p["tx_index"])]) for p in picked],
                outputs=[TransactionOutput(Address.from_primitive(to), amount),
                         TransactionOutput(Address.from_primitive(sender), change)],
                fee=fee, ttl=ttl)
            wit = TransactionWitnessSet(vkey_witnesses=[VerificationKeyWitness(vk, skey.sign(body.hash()))])
            tx = Transaction(body, wit)
            need = a * len(tx.to_cbor()) + b + 200  # small margin
            if need <= fee:
                return tx, fee, change, picked
            fee = need
    raise SystemExit(f"Not enough plain ADA at {sender} for {amount / LOVELACE:g} ADA plus fee and change.")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Send ADA from a key-file wallet, after you confirm.")
    p.add_argument("--wallet", required=True, help="folder with payment.skey and base.addr / payment.addr")
    p.add_argument("--ada", type=float, default=50.0)
    p.add_argument("--to", default=None, help="recipient (default: Lumen's address)")
    args = p.parse_args(argv)

    from pycardano import Address, Network

    to = args.to or (Path.home() / ".config/lumen/wallet/address").read_text().strip()
    if Address.from_primitive(to).network != Network.MAINNET:
        raise SystemExit("That recipient isn't a mainnet address.")
    wallet = Path(args.wallet).expanduser()
    skey = load_signing_key(wallet / "payment.skey")
    sender = sender_address(wallet, skey.to_verification_key().hash())
    if sender == to:
        raise SystemExit("Sender and recipient are the same.")
    amount = round(args.ada * LOVELACE)

    utxos = plain_ada_utxos(sender)
    print(f"From:   {sender}\n        (plain ADA there: {sum(int(u['value']) for u in utxos) / LOVELACE:,.6f})")
    tip = koios("/tip")[0]
    params = koios(f"/epoch_params?_epoch_no={tip['epoch_no']}")[0]
    tx, fee, change, picked = build(utxos, sender, to, amount, skey, params, int(tip["abs_slot"]) + 3600)

    print(f"To:     {to}")
    print(f"Amount: {amount / LOVELACE:,.6f} ADA")
    print(f"Fee:    {fee / LOVELACE:,.6f} ADA")
    print(f"Change: {change / LOVELACE:,.6f} ADA back to you ({len(picked)} coin(s) used)")
    if input("\nSend it? Type yes to send: ").strip().lower() != "yes":
        print("Not sent.")
        return 1
    txid = koios("/submittx", raw=tx.to_cbor())
    print(f"Sent. Transaction id: {txid}\nhttps://cardanoscan.io/transaction/{txid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
