"""Bitcoin raw transactions, scripts and signing.

Scope, stated plainly: this builds and signs ordinary Bitcoin transactions -
P2PKH and P2WPKH inputs, standard outputs, OP_RETURN data - and decodes
scripts so you can see what one says. Bitcoin has no general smart contracts;
what it has is Bitcoin Script, and that is what is here.

Sighashes are checked against the BIP143 test vector, which reproduces a whole
signed transaction byte for byte.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from chainlab.crypto import base58, bech32, secp256k1
from chainlab.crypto.keys import hash160
from chainlab.errors import ValidationError

SIGHASH_ALL = 1
MAX_MONEY = 21_000_000 * 100_000_000
SEQUENCE_FINAL = 0xFFFFFFFF

NETWORKS: dict[str, dict[str, object]] = {
    "mainnet": {"p2pkh": 0x00, "p2sh": 0x05, "hrp": "bc"},
    "testnet": {"p2pkh": 0x6F, "p2sh": 0xC4, "hrp": "tb"},
    "regtest": {"p2pkh": 0x6F, "p2sh": 0xC4, "hrp": "bcrt"},
}

#: Version bytes are chain parameters, not constants: Litecoin's p2pkh is 0x30
#: and Dogecoin's is 0x1E, and neither is Bitcoin's. A chain spec supplies them
#: as a dict with p2pkh / p2sh / (optional) p2sh2 / hrp.

OPCODES: dict[int, str] = {
    0x00: "OP_0",
    0x4F: "OP_1NEGATE",
    0x51: "OP_1",
    0x52: "OP_2",
    0x53: "OP_3",
    0x54: "OP_4",
    0x55: "OP_5",
    0x56: "OP_6",
    0x57: "OP_7",
    0x58: "OP_8",
    0x59: "OP_9",
    0x5A: "OP_10",
    0x5B: "OP_11",
    0x5C: "OP_12",
    0x5D: "OP_13",
    0x5E: "OP_14",
    0x5F: "OP_15",
    0x60: "OP_16",
    0x61: "OP_NOP",
    0x63: "OP_IF",
    0x64: "OP_NOTIF",
    0x67: "OP_ELSE",
    0x68: "OP_ENDIF",
    0x69: "OP_VERIFY",
    0x6A: "OP_RETURN",
    0x6B: "OP_TOALTSTACK",
    0x6C: "OP_FROMALTSTACK",
    0x73: "OP_IFDUP",
    0x74: "OP_DEPTH",
    0x75: "OP_DROP",
    0x76: "OP_DUP",
    0x77: "OP_NIP",
    0x78: "OP_OVER",
    0x79: "OP_PICK",
    0x7A: "OP_ROLL",
    0x7B: "OP_ROT",
    0x7C: "OP_SWAP",
    0x82: "OP_SIZE",
    0x87: "OP_EQUAL",
    0x88: "OP_EQUALVERIFY",
    0x8B: "OP_1ADD",
    0x8C: "OP_1SUB",
    0x92: "OP_ADD",
    0x93: "OP_SUB",
    0xA6: "OP_RIPEMD160",
    0xA7: "OP_SHA1",
    0xA8: "OP_SHA256",
    0xA9: "OP_HASH160",
    0xAA: "OP_HASH256",
    0xAB: "OP_CODESEPARATOR",
    0xAC: "OP_CHECKSIG",
    0xAD: "OP_CHECKSIGVERIFY",
    0xAE: "OP_CHECKMULTISIG",
    0xAF: "OP_CHECKMULTISIGVERIFY",
    0xB1: "OP_CHECKLOCKTIMEVERIFY",
    0xB2: "OP_CHECKSEQUENCEVERIFY",
}


def sha256d(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def varint(value: int) -> bytes:
    if value < 0:
        raise ValidationError("varint cannot be negative")
    if value < 0xFD:
        return bytes([value])
    if value <= 0xFFFF:
        return b"\xfd" + value.to_bytes(2, "little")
    if value <= 0xFFFFFFFF:
        return b"\xfe" + value.to_bytes(4, "little")
    return b"\xff" + value.to_bytes(8, "little")


def read_varint(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise ValidationError("varint runs past the end of the data")
    first = data[offset]
    if first < 0xFD:
        return first, offset + 1
    width, least = {0xFD: (2, 0xFD), 0xFE: (4, 0x10000), 0xFF: (8, 0x100000000)}[first]
    if offset + 1 + width > len(data):
        raise ValidationError("varint is truncated")
    value = int.from_bytes(data[offset + 1 : offset + 1 + width], "little")
    if value < least:
        # Bitcoin Core refuses these ("non-canonical ReadCompactSize()"): with two
        # spellings of one count, the same transaction would have two byte forms,
        # and re-serializing would give a txid other than the bytes' own.
        raise ValidationError(f"varint {value} is written in {width + 1} bytes (non-canonical)")
    return value, offset + 1 + width


def push_data(data: bytes) -> bytes:
    length = len(data)
    if length < 0x4C:
        return bytes([length]) + data
    if length <= 0xFF:
        return b"\x4c" + bytes([length]) + data
    if length <= 0xFFFF:
        return b"\x4d" + length.to_bytes(2, "little") + data
    return b"\x4e" + length.to_bytes(4, "little") + data


def p2pkh_script(h160: bytes) -> bytes:
    if len(h160) != 20:
        raise ValidationError("a P2PKH hash is 20 bytes")
    return b"\x76\xa9" + push_data(h160) + b"\x88\xac"


def p2wpkh_script(h160: bytes) -> bytes:
    if len(h160) != 20:
        raise ValidationError("a P2WPKH hash is 20 bytes")
    return b"\x00" + push_data(h160)


def p2sh_script(h160: bytes) -> bytes:
    if len(h160) != 20:
        raise ValidationError("a P2SH hash is 20 bytes")
    return b"\xa9" + push_data(h160) + b"\x87"


def p2pk_script(public_key: bytes) -> bytes:
    return push_data(public_key) + b"\xac"


def p2tr_script(xonly: bytes) -> bytes:
    if len(xonly) != 32:
        raise ValidationError("a taproot output key is 32 bytes")
    return b"\x51\x20" + xonly


def op_return_script(payload: bytes) -> bytes:
    if len(payload) > 80:
        raise ValidationError("OP_RETURN payloads are limited to 80 bytes by standardness")
    return b"\x6a" + push_data(payload)


def decode_script(script: bytes) -> list[str]:
    """Human-readable disassembly: pushes as hex, known opcodes by name."""
    items: list[str] = []
    offset = 0
    while offset < len(script):
        opcode = script[offset]
        if opcode == 0:
            items.append("OP_0")
            offset += 1
        elif opcode <= 0x4B:
            end = offset + 1 + opcode
            if end > len(script):
                items.append(f"<truncated push of {opcode} bytes>")
                break
            items.append(script[offset + 1 : end].hex())
            offset = end
        elif opcode in (0x4C, 0x4D, 0x4E):
            # OP_PUSHDATA1/2/4: a 1-, 2- or 4-byte little-endian length, then the data
            size = {0x4C: 1, 0x4D: 2, 0x4E: 4}[opcode]
            if offset + 1 + size > len(script):
                items.append(f"<truncated {OPCODES.get(opcode, 'OP_PUSHDATA')} length>")
                break
            length = int.from_bytes(script[offset + 1 : offset + 1 + size], "little")
            start = offset + 1 + size
            if start + length > len(script):
                items.append(f"<truncated push of {length} bytes>")
                break
            items.append(script[start : start + length].hex())
            offset = start + length
        else:
            items.append(OPCODES.get(opcode, f"OP_UNKNOWN(0x{opcode:02x})"))
            offset += 1
    return items


def classify_script(script: bytes) -> str:
    if len(script) == 25 and script[:3] == b"\x76\xa9\x14" and script[23:] == b"\x88\xac":
        return "p2pkh"
    if len(script) == 22 and script[:2] == b"\x00\x14":
        return "p2wpkh"
    if len(script) == 34 and script[:2] == b"\x00\x20":
        return "p2wsh"
    if len(script) == 23 and script[:2] == b"\xa9\x14" and script[-1] == 0x87:
        return "p2sh"
    if len(script) == 35 and script[0] == 0x21 and script[-1] == 0xAC:
        return "p2pk"
    if len(script) == 67 and script[0] == 0x41 and script[1] == 0x04 and script[-1] == 0xAC:
        return "p2pk"  # uncompressed key, as in the earliest coinbase outputs
    if len(script) == 34 and script[:2] == b"\x51\x20":
        return "p2tr"
    if script[:1] == b"\x6a":
        return "op_return"
    if script == b"":
        return "empty"
    return "nonstandard"


def network_params(
    network: str = "regtest", params: Mapping[str, object] | None = None
) -> dict[str, object]:
    """Resolve the version bytes to use: explicit parameters win over a name."""
    if params is not None:
        resolved = dict(params)
    else:
        known = NETWORKS.get(network)
        if known is None:
            raise ValidationError(f"unknown network {network!r}")
        resolved = dict(known)
    if resolved.get("p2pkh") is None or resolved.get("p2sh") is None:
        raise ValidationError(
            "address parameters need p2pkh and p2sh version bytes; "
            "a Bitcoin-family chain declares them in its chain spec"
        )
    resolved.setdefault("hrp", "")
    resolved.setdefault("p2sh2", None)
    return resolved


def address_to_script_pubkey(
    address: str, network: str = "regtest", params: Mapping[str, object] | None = None
) -> bytes:
    resolved = network_params(network, params)
    text = address.strip()
    hrp = str(resolved.get("hrp") or "")
    if hrp and text.lower().startswith(hrp + "1"):
        decoded_hrp, version, program = bech32.decode_segwit(text)
        if decoded_hrp != hrp:
            raise ValidationError(f"address {address!r} is not a {network} address")
        if version == 0 and len(program) == 20:
            return p2wpkh_script(program)
        if version == 0 and len(program) == 32:
            return b"\x00\x20" + program
        if version == 1 and len(program) == 32:
            return p2tr_script(program)
        return bytes([0x50 + version]) + push_data(program)
    payload = base58.decode_check(text)
    if len(payload) != 21:
        raise ValidationError(f"address {address!r} is not a 21-byte base58check payload")
    version, body = payload[0], payload[1:]
    if version == int(str(resolved["p2pkh"])):
        return p2pkh_script(body)
    if version in {int(str(resolved["p2sh"])), int(str(resolved["p2sh2"] or -1))}:
        return p2sh_script(body)
    raise ValidationError(f"address {address!r} has version {version}, not valid for {network}")


def script_pubkey_to_address(
    script: bytes, network: str = "regtest", params: Mapping[str, object] | None = None
) -> str | None:
    resolved = network_params(network, params)
    hrp = str(resolved.get("hrp") or "")
    kind = classify_script(script)
    if kind == "p2pkh":
        return base58.encode_check(bytes([int(str(resolved["p2pkh"]))]) + script[3:23])
    if kind == "p2sh":
        return base58.encode_check(bytes([int(str(resolved["p2sh"]))]) + script[2:22])
    if kind in {"p2wpkh", "p2wsh", "p2tr"} and not hrp:
        # Dogecoin has no segwit: a witness program has no address form there.
        return None
    if kind == "p2wpkh":
        return bech32.encode_segwit(hrp, 0, script[2:22])
    if kind == "p2wsh":
        return bech32.encode_segwit(hrp, 0, script[2:34])
    if kind == "p2tr":
        return bech32.encode_segwit(hrp, 1, script[2:34])
    return None


@dataclass
class TxIn:
    prev_txid: str
    vout: int
    script_sig: bytes = b""
    sequence: int = SEQUENCE_FINAL
    witness: tuple[bytes, ...] = ()

    def serialize(self) -> bytes:
        outpoint = bytes.fromhex(self.prev_txid)[::-1] + self.vout.to_bytes(4, "little")
        return outpoint + varint(len(self.script_sig)) + self.script_sig + self.sequence.to_bytes(4, "little")


@dataclass
class TxOut:
    value: int
    script_pubkey: bytes

    def serialize(self) -> bytes:
        return self.value.to_bytes(8, "little") + varint(len(self.script_pubkey)) + self.script_pubkey


@dataclass
class BitcoinTransaction:
    inputs: list[TxIn] = field(default_factory=list)
    outputs: list[TxOut] = field(default_factory=list)
    version: int = 2
    locktime: int = 0

    def serialize(self, *, with_witness: bool = True) -> bytes:
        has_witness = with_witness and any(txin.witness for txin in self.inputs)
        parts = [self.version.to_bytes(4, "little")]
        if has_witness:
            parts.append(b"\x00\x01")
        parts.append(varint(len(self.inputs)))
        parts.extend(txin.serialize() for txin in self.inputs)
        parts.append(varint(len(self.outputs)))
        parts.extend(txout.serialize() for txout in self.outputs)
        if has_witness:
            for txin in self.inputs:
                parts.append(varint(len(txin.witness)))
                for item in txin.witness:
                    parts.append(varint(len(item)) + item)
        parts.append(self.locktime.to_bytes(4, "little"))
        return b"".join(parts)

    def txid(self) -> str:
        return sha256d(self.serialize(with_witness=False))[::-1].hex()

    def wtxid(self) -> str:
        return sha256d(self.serialize())[::-1].hex()

    def total_out(self) -> int:
        return sum(txout.value for txout in self.outputs)

    @classmethod
    def deserialize(cls, raw: bytes) -> BitcoinTransaction:
        offset = 0
        if len(raw) < 4:
            raise ValidationError("transaction is too short")
        version = int.from_bytes(raw[:4], "little")
        offset = 4
        segwit = False
        if raw[offset : offset + 2] == b"\x00\x01":
            segwit = True
            offset += 2
        count, offset = read_varint(raw, offset)
        inputs: list[TxIn] = []
        for _ in range(count):
            if offset + 36 > len(raw):
                raise ValidationError("input is truncated")
            prev = raw[offset : offset + 32][::-1].hex()
            vout = int.from_bytes(raw[offset + 32 : offset + 36], "little")
            offset += 36
            script_len, offset = read_varint(raw, offset)
            script_sig = raw[offset : offset + script_len]
            offset += script_len
            sequence = int.from_bytes(raw[offset : offset + 4], "little")
            offset += 4
            inputs.append(TxIn(prev_txid=prev, vout=vout, script_sig=script_sig, sequence=sequence))
        out_count, offset = read_varint(raw, offset)
        outputs: list[TxOut] = []
        for _ in range(out_count):
            value = int.from_bytes(raw[offset : offset + 8], "little")
            offset += 8
            script_len, offset = read_varint(raw, offset)
            outputs.append(TxOut(value=value, script_pubkey=raw[offset : offset + script_len]))
            offset += script_len
        if segwit:
            for txin in inputs:
                item_count, offset = read_varint(raw, offset)
                items = []
                for _ in range(item_count):
                    item_len, offset = read_varint(raw, offset)
                    items.append(raw[offset : offset + item_len])
                    offset += item_len
                txin.witness = tuple(items)
            if not any(txin.witness for txin in inputs):
                # Bitcoin Core: "Superfluous witness record". Without this check the
                # marker and flag would be dropped on re-serializing, giving other bytes.
                raise ValidationError(
                    "transaction has the segwit marker but no witness data (superfluous witness record)"
                )
        locktime = int.from_bytes(raw[offset : offset + 4], "little")
        offset += 4
        if offset != len(raw):
            raise ValidationError("transaction has trailing bytes")
        return cls(inputs=inputs, outputs=outputs, version=version, locktime=locktime)


def legacy_sighash(
    tx: BitcoinTransaction, index: int, script_code: bytes, sighash_type: int = SIGHASH_ALL
) -> bytes:
    """Pre-segwit sighash (SIGHASH_ALL only)."""
    if sighash_type != SIGHASH_ALL:
        raise ValidationError("only SIGHASH_ALL is implemented")
    if not 0 <= index < len(tx.inputs):
        raise ValidationError("input index is out of range")
    copies = [
        TxIn(prev_txid=txin.prev_txid, vout=txin.vout, script_sig=b"", sequence=txin.sequence)
        for txin in tx.inputs
    ]
    copies[index] = replace(copies[index], script_sig=script_code)
    unsigned = BitcoinTransaction(
        inputs=copies, outputs=list(tx.outputs), version=tx.version, locktime=tx.locktime
    )
    return sha256d(unsigned.serialize(with_witness=False) + sighash_type.to_bytes(4, "little"))


def segwit_v0_sighash(
    tx: BitcoinTransaction,
    index: int,
    script_code: bytes,
    amount: int,
    sighash_type: int = SIGHASH_ALL,
) -> bytes:
    """BIP143 sighash (SIGHASH_ALL only)."""
    if sighash_type != SIGHASH_ALL:
        raise ValidationError("only SIGHASH_ALL is implemented")
    if not 0 <= index < len(tx.inputs):
        raise ValidationError("input index is out of range")
    prevouts = b"".join(
        bytes.fromhex(txin.prev_txid)[::-1] + txin.vout.to_bytes(4, "little") for txin in tx.inputs
    )
    sequences = b"".join(txin.sequence.to_bytes(4, "little") for txin in tx.inputs)
    outputs = b"".join(txout.serialize() for txout in tx.outputs)
    txin = tx.inputs[index]
    preimage = b"".join(
        [
            tx.version.to_bytes(4, "little"),
            sha256d(prevouts),
            sha256d(sequences),
            bytes.fromhex(txin.prev_txid)[::-1],
            txin.vout.to_bytes(4, "little"),
            varint(len(script_code)),
            script_code,
            amount.to_bytes(8, "little"),
            txin.sequence.to_bytes(4, "little"),
            sha256d(outputs),
            tx.locktime.to_bytes(4, "little"),
            sighash_type.to_bytes(4, "little"),
        ]
    )
    return sha256d(preimage)


def der_encode(r: int, s: int) -> bytes:
    def integer(value: int) -> bytes:
        body = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
        if body[0] & 0x80:
            body = b"\x00" + body
        return b"\x02" + bytes([len(body)]) + body

    body = integer(r) + integer(s)
    return b"\x30" + bytes([len(body)]) + body


def sign_p2pkh(
    tx: BitcoinTransaction,
    index: int,
    private_key: int,
    sighash_type: int = SIGHASH_ALL,
) -> BitcoinTransaction:
    public_key = secp256k1.private_key_to_public(private_key, compressed=True)
    script_code = p2pkh_script(hash160(public_key))
    digest = legacy_sighash(tx, index, script_code, sighash_type)
    signature = secp256k1.sign(private_key, digest)
    der = der_encode(signature.r, signature.s) + bytes([sighash_type])
    tx.inputs[index] = replace(tx.inputs[index], script_sig=push_data(der) + push_data(public_key))
    return tx


def sign_p2wpkh(
    tx: BitcoinTransaction,
    index: int,
    private_key: int,
    amount: int,
    sighash_type: int = SIGHASH_ALL,
) -> BitcoinTransaction:
    public_key = secp256k1.private_key_to_public(private_key, compressed=True)
    script_code = p2pkh_script(hash160(public_key))
    digest = segwit_v0_sighash(tx, index, script_code, amount, sighash_type)
    signature = secp256k1.sign(private_key, digest)
    der = der_encode(signature.r, signature.s) + bytes([sighash_type])
    tx.inputs[index] = replace(tx.inputs[index], script_sig=b"", witness=(der, public_key))
    return tx


def select_utxos(utxos: Sequence[tuple[str, int, int]], target: int) -> list[tuple[str, int, int]]:
    """Largest-first selection. *utxos* are (txid, vout, value) triples."""
    if target <= 0:
        raise ValidationError("target must be positive")
    chosen: list[tuple[str, int, int]] = []
    total = 0
    for utxo in sorted(utxos, key=lambda item: item[2], reverse=True):
        chosen.append(utxo)
        total += utxo[2]
        if total >= target:
            return chosen
    raise ValidationError(f"insufficient funds: {total} available, {target} needed")


def build_send(
    utxos: Sequence[tuple[str, int, int]],
    to_script: bytes,
    amount: int,
    change_script: bytes | None = None,
    fee: int = 1000,
) -> BitcoinTransaction:
    """Build an unsigned send: inputs from *utxos*, one payment, one change."""
    if amount <= 0:
        raise ValidationError("amount must be positive")
    if amount > MAX_MONEY:
        raise ValidationError("amount exceeds the bitcoin supply")
    chosen = select_utxos(utxos, amount + fee)
    inputs = [TxIn(prev_txid=txid, vout=vout) for txid, vout, _ in chosen]
    outputs = [TxOut(value=amount, script_pubkey=to_script)]
    change = sum(value for _, _, value in chosen) - amount - fee
    if change < 0:
        raise ValidationError(f"insufficient funds for a {fee} satoshi fee")
    if change and change_script is not None:
        outputs.append(TxOut(value=change, script_pubkey=change_script))
    elif change and change_script is None:
        raise ValidationError("change is owed but no change script was supplied")
    return BitcoinTransaction(inputs=inputs, outputs=outputs)


def describe_transaction(tx: BitcoinTransaction, network: str = "regtest") -> dict[str, object]:
    return {
        "txid": tx.txid(),
        "wtxid": tx.wtxid(),
        "version": tx.version,
        "locktime": tx.locktime,
        "size": len(tx.serialize()),
        "total_out": tx.total_out(),
        "inputs": [
            {
                "prev_txid": txin.prev_txid,
                "vout": txin.vout,
                "sequence": txin.sequence,
                "script_sig": txin.script_sig.hex(),
                "witness_items": len(txin.witness),
            }
            for txin in tx.inputs
        ],
        "outputs": [
            {
                "value": txout.value,
                "type": classify_script(txout.script_pubkey),
                "address": script_pubkey_to_address(txout.script_pubkey, network),
                "script": decode_script(txout.script_pubkey),
            }
            for txout in tx.outputs
        ],
    }


def iter_addresses(tx: BitcoinTransaction, network: str = "regtest") -> Iterable[str]:
    for txout in tx.outputs:
        address = script_pubkey_to_address(txout.script_pubkey, network)
        if address:
            yield address
