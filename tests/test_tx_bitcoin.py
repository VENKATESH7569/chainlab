"""Bitcoin transactions, scripts and sighashes, against BIP143 and friends."""

from __future__ import annotations

import pytest

from chainlab.crypto import secp256k1
from chainlab.crypto.keys import hash160
from chainlab.errors import ValidationError
from chainlab.tx import btc_tx

UNSIGNED = (
    "0100000002fff7f7881a8099afa6940d42d1e7f6362bec38171ea3edf433541db4e4ad969f00000000"
    "00eeffffffef51e1b804cc89d182d279655c3aa89e815b1b309fe287d9b2b55d57b90ec68a01000000"
    "00ffffffff02202cb206000000001976a9148280b37df378db99f66f85c95a783a76ac7a6d5988ac90"
    "93510d000000001976a9143bde42dbee7e4dbe6a21b2d50ce2f0167faa815988ac11000000"
)
SIGNED = (
    "01000000000102fff7f7881a8099afa6940d42d1e7f6362bec38171ea3edf433541db4e4ad969f0000"
    "0000494830450221008b9d1dc26ba6a9cb62127b02742fa9d754cd3bebf337f7a55d114c8e5cdd30be02"
    "2040529b194ba3f9281a99f2b1c0a19c0489bc22ede944ccf4ecbab4cc618ef3ed01eeffffffef51e1b8"
    "04cc89d182d279655c3aa89e815b1b309fe287d9b2b55d57b90ec68a0100000000ffffffff02202cb206"
    "000000001976a9148280b37df378db99f66f85c95a783a76ac7a6d5988ac9093510d000000001976a914"
    "3bde42dbee7e4dbe6a21b2d50ce2f0167faa815988ac000247304402203609e17b84f6a7d30c80bfa610"
    "b5b4542f32a8a0d5447a12fb1366d7f01cc44a0220573a954c4518331561406f90300e8f3358f51928d4"
    "3c212a8caed02de67eebee0121025476c2e83188368da1ff3e292e7acafcdb3566bb0ad253f62fc70f07"
    "aeee635711000000"
)
KEY_P2PK = secp256k1.parse_private_key("bbc27228ddcb9209d7fd6f36b02f7dfa6252af40bb2f1cbc7a557da8027ff866")
KEY_P2WPKH = secp256k1.parse_private_key("619c335025c7f4012e556c2a58b2506e30b8511b53ade95ea316fd8c3286feb9")


def test_bip143_vector_reproduces_the_signed_transaction() -> None:
    tx = btc_tx.BitcoinTransaction.deserialize(bytes.fromhex(UNSIGNED))
    public = secp256k1.private_key_to_public(KEY_P2PK, compressed=True)
    digest = btc_tx.legacy_sighash(tx, 0, btc_tx.p2pk_script(public))
    signature = secp256k1.sign(KEY_P2PK, digest)
    tx.inputs[0].script_sig = btc_tx.push_data(btc_tx.der_encode(signature.r, signature.s) + b"\x01")
    tx = btc_tx.sign_p2wpkh(tx, 1, KEY_P2WPKH, 600_000_000)
    assert tx.serialize().hex() == SIGNED


def test_bip143_segwit_sighash_matches_the_spec() -> None:
    tx = btc_tx.BitcoinTransaction.deserialize(bytes.fromhex(UNSIGNED))
    public = secp256k1.private_key_to_public(KEY_P2WPKH, compressed=True)
    digest = btc_tx.segwit_v0_sighash(tx, 1, btc_tx.p2pkh_script(hash160(public)), 600_000_000)
    assert digest.hex() == "c37af31116d1b27caf68aae9e3ac82f1477929014d5b917657d0eb49478cb670"


def test_deserialize_round_trip() -> None:
    tx = btc_tx.BitcoinTransaction.deserialize(bytes.fromhex(UNSIGNED))
    assert tx.serialize(with_witness=False).hex() == UNSIGNED
    assert tx.version == 1
    assert tx.locktime == 17
    assert len(tx.inputs) == 2
    assert tx.total_out() == 0x06B22C20 + 0x0D519390


def test_txid_is_stable_and_hex() -> None:
    tx = btc_tx.BitcoinTransaction.deserialize(bytes.fromhex(SIGNED))
    assert len(tx.txid()) == 64
    assert tx.txid() != tx.wtxid()


def test_deserialize_rejects_trailing_bytes() -> None:
    with pytest.raises(ValidationError):
        btc_tx.BitcoinTransaction.deserialize(bytes.fromhex(UNSIGNED) + b"\x00")


def test_varint_boundaries() -> None:
    cases = ((0, "00"), (252, "fc"), (253, "fdfd00"), (65535, "fdffff"), (65536, "fe00000100"))
    for value, expected in cases:
        encoded = btc_tx.varint(value)
        assert encoded.hex() == expected
        assert btc_tx.read_varint(encoded, 0) == (value, len(encoded))


def test_varint_rejects_truncation() -> None:
    with pytest.raises(ValidationError):
        btc_tx.read_varint(b"\xfd\x01", 0)


def test_script_classification() -> None:
    assert btc_tx.classify_script(btc_tx.p2pkh_script(b"\x11" * 20)) == "p2pkh"
    assert btc_tx.classify_script(btc_tx.p2wpkh_script(b"\x11" * 20)) == "p2wpkh"
    assert btc_tx.classify_script(btc_tx.p2sh_script(b"\x11" * 20)) == "p2sh"
    assert btc_tx.classify_script(btc_tx.p2tr_script(b"\x11" * 32)) == "p2tr"
    assert btc_tx.classify_script(btc_tx.op_return_script(b"chainlab")) == "op_return"
    assert btc_tx.classify_script(b"\x51") == "nonstandard"
    assert btc_tx.classify_script(b"") == "empty"


def test_script_disassembly() -> None:
    script = btc_tx.p2pkh_script(bytes.fromhex("89abcdef" * 5))
    assert btc_tx.decode_script(script) == [
        "OP_DUP",
        "OP_HASH160",
        "89abcdef" * 5,
        "OP_EQUALVERIFY",
        "OP_CHECKSIG",
    ]


def test_op_return_is_limited() -> None:
    with pytest.raises(ValidationError):
        btc_tx.op_return_script(b"x" * 81)


def test_address_script_round_trip_regtest() -> None:
    address = "bcrt1ql3e9pgs3mmwuwrh95fecme0s0qtn2880hlwwpw"
    script = btc_tx.address_to_script_pubkey(address, "regtest")
    assert btc_tx.classify_script(script) == "p2wpkh"
    assert btc_tx.script_pubkey_to_address(script, "regtest") == address


def test_address_script_round_trip_mainnet_p2pkh() -> None:
    address = "16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvM"
    script = btc_tx.address_to_script_pubkey(address, "mainnet")
    assert btc_tx.classify_script(script) == "p2pkh"
    assert btc_tx.script_pubkey_to_address(script, "mainnet") == address


def test_address_from_another_network_is_refused() -> None:
    with pytest.raises(ValidationError):
        btc_tx.address_to_script_pubkey("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4", "regtest")


def test_taproot_address_round_trip() -> None:
    xonly = bytes.fromhex("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
    script = btc_tx.p2tr_script(xonly)
    address = btc_tx.script_pubkey_to_address(script, "regtest")
    assert address.startswith("bcrt1p")
    assert btc_tx.address_to_script_pubkey(address, "regtest") == script


def test_utxo_selection_prefers_large_outputs() -> None:
    utxos = [("aa" * 32, 0, 10_000), ("bb" * 32, 1, 100_000), ("cc" * 32, 2, 5_000)]
    assert btc_tx.select_utxos(utxos, 50_000) == [("bb" * 32, 1, 100_000)]


def test_utxo_selection_reports_insufficient_funds() -> None:
    with pytest.raises(ValidationError):
        btc_tx.select_utxos([("aa" * 32, 0, 1_000)], 50_000)


def test_build_send_adds_change() -> None:
    tx = btc_tx.build_send(
        [("aa" * 32, 0, 100_000)],
        btc_tx.p2wpkh_script(b"\x11" * 20),
        60_000,
        change_script=btc_tx.p2wpkh_script(b"\x22" * 20),
        fee=1_000,
    )
    assert tx.total_out() == 99_000
    assert len(tx.outputs) == 2


def test_build_send_refuses_an_absurd_amount() -> None:
    with pytest.raises(ValidationError):
        btc_tx.build_send([("aa" * 32, 0, 10**18)], btc_tx.p2wpkh_script(b"\x11" * 20), btc_tx.MAX_MONEY + 1)


def test_build_send_needs_a_change_script_when_change_is_owed() -> None:
    with pytest.raises(ValidationError):
        btc_tx.build_send([("aa" * 32, 0, 100_000)], btc_tx.p2wpkh_script(b"\x11" * 20), 60_000)


def test_sign_p2pkh_puts_a_signature_in_the_script_sig() -> None:
    tx = btc_tx.BitcoinTransaction(
        inputs=[btc_tx.TxIn(prev_txid="aa" * 32, vout=0)],
        outputs=[btc_tx.TxOut(value=50_000, script_pubkey=btc_tx.p2wpkh_script(b"\x22" * 20))],
    )
    signed = btc_tx.sign_p2pkh(tx, 0, KEY_P2PK)
    assert signed.inputs[0].script_sig
    assert signed.inputs[0].witness == ()
    assert len(signed.inputs[0].script_sig) > 60


def test_sign_p2wpkh_puts_a_witness_on_the_input() -> None:
    tx = btc_tx.BitcoinTransaction(
        inputs=[btc_tx.TxIn(prev_txid="bb" * 32, vout=1)],
        outputs=[btc_tx.TxOut(value=50_000, script_pubkey=btc_tx.p2wpkh_script(b"\x22" * 20))],
    )
    signed = btc_tx.sign_p2wpkh(tx, 0, KEY_P2WPKH, 60_000)
    assert len(signed.inputs[0].witness) == 2
    assert signed.inputs[0].script_sig == b""


def test_only_sighash_all_is_accepted() -> None:
    tx = btc_tx.BitcoinTransaction(inputs=[btc_tx.TxIn(prev_txid="aa" * 32, vout=0)], outputs=[])
    with pytest.raises(ValidationError):
        btc_tx.legacy_sighash(tx, 0, b"", sighash_type=0x81)
    with pytest.raises(ValidationError):
        btc_tx.segwit_v0_sighash(tx, 0, b"", 1, sighash_type=0x81)


def test_describe_transaction_reports_outputs() -> None:
    described = btc_tx.describe_transaction(
        btc_tx.BitcoinTransaction.deserialize(bytes.fromhex(UNSIGNED)), "regtest"
    )
    assert described["version"] == 1
    assert len(described["outputs"]) == 2  # type: ignore[arg-type]
    assert described["outputs"][0]["type"] == "p2pkh"  # type: ignore[index]


# -- CompactSize: the shortest spelling only, as Bitcoin Core reads it ---------
# Found by fuzzing with sec-lab (https://github.com/simomistralii/sec-lab): the
# 12 bytes below used to deserialize, then re-serialize to other bytes, so the
# txid shown was not the hash of the transaction given.
_PADDED_COUNT = b"\x01\x00\x00\x00\xfd\x00\x00\x00\x00\x00\x00\xfd"


@pytest.mark.parametrize(
    "raw",
    [b"\xfd\x00\x00", b"\xfd\xfc\x00", b"\xfe\xff\xff\x00\x00", b"\xff\xff\xff\xff\xff\x00\x00\x00\x00"],
)
def test_a_longer_compact_size_spelling_is_refused(raw: bytes) -> None:
    with pytest.raises(ValidationError, match="non-canonical"):
        btc_tx.read_varint(raw, 0)


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        (b"\xfc", 0xFC),
        (b"\xfd\xfd\x00", 0xFD),
        (b"\xfe\x00\x00\x01\x00", 0x10000),
        (b"\xff\x00\x00\x00\x00\x01\x00\x00\x00", 2**32),
    ],
)
def test_the_shortest_compact_size_spelling_is_read(raw: bytes, value: int) -> None:
    assert btc_tx.read_varint(raw, 0) == (value, len(raw))


def test_a_transaction_with_a_padded_count_is_refused() -> None:
    with pytest.raises(ValidationError, match="non-canonical"):
        btc_tx.BitcoinTransaction.deserialize(_PADDED_COUNT)


# Also found by sec-lab's round trip: the segwit marker and flag with every
# witness empty. Bitcoin Core refuses it ("Superfluous witness record"); chainlab
# read it and re-serialized it without the marker, so the bytes changed.
def test_a_segwit_marker_without_witness_data_is_refused() -> None:
    legacy_body = (
        b"\x01" + b"\x11" * 32 + b"\x00\x00\x00\x00" + b"\x00" + b"\xff\xff\xff\xff"
        b"\x01" + (1000).to_bytes(8, "little") + b"\x16\x00\x14" + b"\x22" * 20
    )
    raw = b"\x02\x00\x00\x00" + b"\x00\x01" + legacy_body + b"\x00" + b"\x00\x00\x00\x00"
    with pytest.raises(ValidationError, match="superfluous witness"):
        btc_tx.BitcoinTransaction.deserialize(raw)
    legacy = b"\x02\x00\x00\x00" + legacy_body + b"\x00\x00\x00\x00"
    assert btc_tx.BitcoinTransaction.deserialize(legacy).serialize() == legacy
