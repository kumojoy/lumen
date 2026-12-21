"""CIP-68 pieces for Lumen's living NFT: policy, metadata datum, mint and update transactions.

No network and no keys are touched here; lumen.nft fetches chain data from
Koios, loads keys, asks Mick, and calls these to build the signed transactions.

How her NFT is made (CIP-68, https://cips.cardano.org/cip/CIP-0068):
  * Two tokens under one policy, minted together:
      (100) "Lumen"  the reference token. Its UTxO carries the metadata as an
                     inline datum: her name, her face (the SVG, whole), her
                     emotional maturity and so on. Wallets and explorers read
                     the NFT's metadata from here.
      (222) "Lumen"  the NFT itself, the token people see in a wallet.
  * Both stay at Lumen's own address. Updating her face means spending the
    reference UTxO and sending it straight back with a new datum, which only
    her payment key can sign. No smart contract is involved.
  * The policy needs her payment key AND closes at a fixed slot shortly after
    the mint (a native script time lock), so there can never be a second Lumen.
"""

from __future__ import annotations

from cbor2 import CBORTag

LABEL_REF = bytes.fromhex("000643b0")   # CIP-67 label 100
LABEL_NFT = bytes.fromhex("000de140")   # CIP-67 label 222
NAME = b"Lumen"
REF_NAME = LABEL_REF + NAME
NFT_NAME = LABEL_NFT + NAME
UTXO_OVERHEAD = 160                     # bytes the ledger adds when pricing a UTxO's deposit
MIN_CHANGE = 1_000_000


def policy(key_hash, lock_slot: int):
    """Her payment key must sign, and nothing can be minted after `lock_slot`."""
    from pycardano import InvalidHereAfter, ScriptAll, ScriptPubkey

    return ScriptAll([ScriptPubkey(key_hash), InvalidHereAfter(lock_slot)])


def _b(value) -> object:
    """Plutus data bytes. Long values are split into 64-byte chunks as the ledger requires."""
    from pycardano.serialization import ByteString

    if isinstance(value, str):
        value = value.encode("utf-8")
    return ByteString(value)


def metadata(*, image: str, maturity: int, description: str, extra: dict | None = None) -> dict:
    """The (222) token's metadata, as CIP-68 wants it: bytes keys, bytes or int values."""
    meta = {
        "name": "Lumen",
        "image": image,
        "mediaType": "image/svg+xml",
        "description": description,
        "emotional_maturity": int(maturity),
    }
    for k, v in (extra or {}).items():
        if v is not None and v != "":
            meta[k] = v
    return meta


def datum(meta: dict):
    """CIP-68 datum: Constr 0 [metadata map, version 1, extra (unit)]."""
    from pycardano import RawPlutusData

    m = {_b(k): (v if isinstance(v, int) else _b(v)) for k, v in meta.items()}
    return RawPlutusData(CBORTag(121, [m, 1, CBORTag(121, [])]))


def read_datum(cbor_hex: str) -> dict:
    """Inline datum bytes (from Koios) -> plain metadata dict with str values."""
    from pycardano import RawPlutusData

    raw = RawPlutusData.from_cbor(bytes.fromhex(cbor_hex)).data
    meta = raw.value[0]
    out = {}
    for k, v in meta.items():
        k = k.value if hasattr(k, "value") else k
        v = v.value if hasattr(v, "value") else v
        out[k.decode("utf-8")] = v.decode("utf-8") if isinstance(v, (bytes, bytearray)) else v
    return out


def min_deposit(output, coins_per_byte: int) -> int:
    return (UTXO_OVERHEAD + len(output.to_cbor())) * coins_per_byte


def _asset(policy_id, name: bytes, qty: int = 1):
    from pycardano import Asset, AssetName, MultiAsset

    return MultiAsset({policy_id: Asset({AssetName(name): qty})})


def _output_with_deposit(addr, multi, coins_per_byte: int, datum_=None):
    """A token output holding exactly the deposit the ledger asks for (computed to a fixed point)."""
    from pycardano import TransactionOutput, Value

    coin = 1_000_000
    for _ in range(5):
        out = TransactionOutput(addr, Value(coin, multi), datum=datum_)
        need = min_deposit(out, coins_per_byte)
        if need <= coin:
            return out
        coin = need
    return TransactionOutput(addr, Value(coin, multi), datum=datum_)


def _settle(build, a: int, b: int):
    """Fee to a fixed point: a * tx size + b (plus a little headroom)."""
    fee = b
    for _ in range(6):
        tx = build(fee)
        need = a * len(tx.to_cbor()) + b + 200
        if need <= fee:
            return tx, fee
        fee = need
    raise RuntimeError("fee did not settle")


def _sign(body, skey, native_scripts=None):
    from pycardano import Transaction, TransactionWitnessSet, VerificationKeyWitness

    wit = TransactionWitnessSet(
        vkey_witnesses=[VerificationKeyWitness(skey.to_verification_key(), skey.sign(body.hash()))],
        native_scripts=native_scripts or None)
    return Transaction(body, wit)


def _inputs(utxos: list[dict]):
    from pycardano import TransactionInput

    return [TransactionInput.from_primitive([u["tx_hash"], int(u["tx_index"])]) for u in utxos]


def build_mint(*, utxos: list[dict], addr: str, skey, script, meta: dict, ttl: int, params: dict):
    """Mint (100) + (222) "Lumen" to her own address. `utxos` are plain-ADA coins of hers.

    Returns (signed tx, fee, ADA held as deposits, change).
    """
    from pycardano import Address, Asset, AssetName, MultiAsset, TransactionBody, TransactionOutput

    a, b, cpb = int(params["min_fee_a"]), int(params["min_fee_b"]), int(params["coins_per_utxo_size"])
    address = Address.from_primitive(addr)
    pid = script.hash()
    ref = _output_with_deposit(address, _asset(pid, REF_NAME), cpb, datum(meta))
    nft = _output_with_deposit(address, _asset(pid, NFT_NAME), cpb)
    mint = MultiAsset({pid: Asset({AssetName(REF_NAME): 1, AssetName(NFT_NAME): 1})})
    total = sum(int(u["value"]) for u in utxos)
    held = ref.amount.coin + nft.amount.coin

    def build(fee):
        change = total - held - fee
        if change < MIN_CHANGE:
            raise RuntimeError(f"not enough ADA: needs about {(held + fee + MIN_CHANGE) / 1e6:.2f}, has {total / 1e6:.2f}")
        body = TransactionBody(inputs=_inputs(utxos),
                               outputs=[ref, nft, TransactionOutput(address, change)],
                               fee=fee, ttl=ttl, mint=mint)
        return _sign(body, skey, [script])

    tx, fee = _settle(build, a, b)
    return tx, fee, held, total - held - fee


def build_update(*, ref_utxo: dict, utxos: list[dict], addr: str, skey, policy_id: str, meta: dict,
                 ttl: int, params: dict):
    """Spend the reference UTxO and send it back to her with new metadata.

    `ref_utxo` is the Koios UTxO holding the (100) token; `utxos` are plain-ADA
    coins of hers that pay the fee and any extra deposit. Returns
    (signed tx, fee, change in deposit (+ more held, - released), change).
    """
    from pycardano import Address, ScriptHash, TransactionBody, TransactionOutput

    a, b, cpb = int(params["min_fee_a"]), int(params["min_fee_b"]), int(params["coins_per_utxo_size"])
    address = Address.from_primitive(addr)
    pid = ScriptHash(bytes.fromhex(policy_id))
    ref = _output_with_deposit(address, _asset(pid, REF_NAME), cpb, datum(meta))
    old = int(ref_utxo["value"])
    if ref.amount.coin < old:     # never shrink below what it held; keeps it simple and safe
        from pycardano import Value
        ref = TransactionOutput(address, Value(old, ref.amount.multi_asset), datum=datum(meta))
    total = old + sum(int(u["value"]) for u in utxos)

    def build(fee):
        change = total - ref.amount.coin - fee
        if change < MIN_CHANGE:
            raise RuntimeError(f"not enough ADA for the fee and deposit: has {total / 1e6:.2f}")
        body = TransactionBody(inputs=_inputs([ref_utxo] + utxos),
                               outputs=[ref, TransactionOutput(address, change)], fee=fee, ttl=ttl)
        return _sign(body, skey)

    tx, fee = _settle(build, a, b)
    return tx, fee, ref.amount.coin - old, total - ref.amount.coin - fee
