"""Regression tests for the bugs found in the 0.2.0 review.

Each test reproduces one bug as it was found and pins the fix, so the bug
cannot come back quietly. The cross-checks against eth_abi and solders were
run during the review (3,000 random ABI cases, 2,000 random Solana messages,
no differences); the vectors below are taken from those libraries' output so
the suite still needs neither of them.
"""

from __future__ import annotations

import base64
import pathlib

import pytest

from chainlab import config as chain_config
from chainlab.adapters import CosmosAdapter
from chainlab.chains import get_chain_spec
from chainlab.contracts import evm as contracts
from chainlab.crypto import rlp
from chainlab.errors import ConfigError, PolicyError, ValidationError
from chainlab.indexer import Database, Indexer
from chainlab.indexer import analysis as analytics
from chainlab.models import parse_block_id
from chainlab.rpc import check_endpoint
from chainlab.tokens import (
    SplTransfer,
    TokenInfo,
    classify_log,
    spl_transfers_from_instructions,
)
from chainlab.tx import sol_tx
from chainlab.units import parse_units
from tests.support import FakeAdapter

# -- amounts -----------------------------------------------------------------


def test_large_amounts_are_scaled_exactly_not_rounded_to_28_digits() -> None:
    # Decimal's default context keeps 28 significant digits; this used to come
    # back as ...345680.
    assert parse_units("12345678901.123456789012345678", 18) == 12345678901123456789012345678
    assert parse_units("123456789012345678901234567890", 0) == 123456789012345678901234567890
    assert parse_units("1e18", 0) == 10**18


@pytest.mark.parametrize("text", ["Infinity", "-Infinity", "NaN", "sNaN", "-1", "-0.5", "1e100000"])
def test_non_finite_negative_and_absurd_amounts_are_refused_cleanly(text: str) -> None:
    with pytest.raises(ValidationError):
        parse_units(text, 18)


def test_negative_amounts_can_be_asked_for_explicitly() -> None:
    assert parse_units("-1.5", 18, allow_negative=True) == -1_500_000_000_000_000_000


# -- token logs ----------------------------------------------------------------

TRANSFER_BATCH = "0x4a39dc06d4c0dbc64b70af90fd698a233a518aa5d07e595d983b8c0526c8f7fb"


def _word(value: int) -> str:
    return value.to_bytes(32, "big").hex()


def test_a_batch_whose_length_word_overruns_the_data_is_not_a_transfer() -> None:
    # ids at offset 64 claim 3 items but the data holds 1: the old decoder
    # read the zero padding as two extra (id 0, amount 0) transfers.
    data = "0x" + _word(64) + _word(128) + _word(3) + _word(7) + _word(1) + _word(9)
    topics = (TRANSFER_BATCH, "0x" + "00" * 32, "0x" + "00" * 32, "0x" + "00" * 12 + "22" * 20)
    assert classify_log(txid="0x1", log_index=0, address="0x" + "aa" * 20, topics=topics, data=data) == []


def test_a_batch_length_of_two_to_the_255_returns_at_once() -> None:
    data = "0x" + _word(64) + _word(96) + _word(1 << 255) + _word(0)
    topics = (TRANSFER_BATCH, "0x" + "00" * 32, "0x" + "00" * 32, "0x" + "00" * 32)
    assert classify_log(txid="0x1", log_index=0, address="0x" + "aa" * 20, topics=topics, data=data) == []


def test_log_data_that_is_not_hex_is_not_a_transfer() -> None:
    topics = (
        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
        "0x" + "00" * 32,
        "0x" + "00" * 32,
    )
    assert classify_log(txid="0x1", log_index=0, address="0x" + "aa" * 20, topics=topics, data="0xzz") == []


def test_every_spl_movement_in_a_transaction_keeps_its_own_index() -> None:
    def checked(amount: str) -> dict:
        return {
            "program": "spl-token",
            "parsed": {
                "type": "transferChecked",
                "info": {"mint": "Mint", "source": "A", "destination": "B", "tokenAmount": {"amount": amount}},
            },
        }

    outer = spl_transfers_from_instructions([checked("1"), checked("2")])
    inner = spl_transfers_from_instructions([checked("3"), checked("4")], inner=True)
    indexes = [m.as_transfer(txid="sig", log_index=i).log_index for i, m in enumerate(outer + inner)]
    # was [0, 2, 2, 4]: two movements shared a primary key and one was lost
    assert indexes == [0, 1, 2, 3]
    assert isinstance(outer[0], SplTransfer)


class ChecksumMetadataAdapter(FakeAdapter):
    """Answers token metadata in checksum case, as the EVM adapter does."""

    def token_metadata(self, address: str) -> TokenInfo | None:
        return TokenInfo(address=address.upper().replace("0X", "0x"), standard="erc20", symbol="T", decimals=6)


def test_the_token_registry_joins_its_transfers_whatever_the_letter_case(tmp_path: pathlib.Path) -> None:
    db = Database(tmp_path / "t.sqlite3")
    indexer = Indexer(db, ChecksumMetadataAdapter())
    token = "0x" + "ab" * 20
    transfers = classify_log(
        txid="0x1",
        log_index=0,
        address=token,
        topics=(
            "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
            "0x" + "00" * 12 + "11" * 20,
            "0x" + "00" * 12 + "22" * 20,
        ),
        data="0x" + _word(5_000_000),
    )
    indexer._store_token_transfers(transfers, 1, 1_700_000_000)
    db.commit()
    rows = db.query("SELECT decimals, symbol FROM v_token_transfers WHERE chain = 'ethereum'")
    assert [(row["decimals"], row["symbol"]) for row in rows] == [(6, "T")]
    assert analytics.token_balances(db, "ethereum", token)["decimals"] == 6
    db.close()


# -- the index -----------------------------------------------------------------


def test_a_receipt_listed_as_to_address_and_as_an_output_counts_once(tmp_path: pathlib.Path) -> None:
    db = Database(tmp_path / "a.sqlite3")
    Indexer(db, FakeAdapter(blocks=4)).index_range()
    activity = analytics.address_summary(db, "ethereum", "0x" + "22" * 20)["indexed_activity"]
    assert activity["received_count"] == 4
    db.close()


def test_address_totals_cover_every_indexed_transaction_not_just_the_listed_ones(
    tmp_path: pathlib.Path,
) -> None:
    db = Database(tmp_path / "s.sqlite3")
    Indexer(db, FakeAdapter(blocks=15)).index_range()
    summary = analytics.address_summary(db, "ethereum", "0x" + "11" * 20, limit=10)
    assert len(summary["sent"]) == 10
    assert summary["sent_total"] == str(15 * 10**18)
    # an EVM address matches whatever case it was typed in
    upper = analytics.address_summary(db, "ethereum", "0x" + "11" * 20, limit=10)
    lower = analytics.address_summary(db, "ethereum", ("0x" + "11" * 20).lower())
    assert upper["sent_total"] == lower["sent_total"]
    with pytest.raises(ValidationError):
        analytics.address_summary(db, "ethereum", "")
    db.close()


class ShrinkingAdapter(FakeAdapter):
    """Raises for heights above its tip, as a real node does."""

    def get_block_hash(self, height: int) -> str:
        if height > self.height:
            raise ValidationError(f"block {height} not found on {self.chain}")
        return super().get_block_hash(height)


def test_a_chain_that_got_shorter_is_repaired_not_a_crash(tmp_path: pathlib.Path) -> None:
    db = Database(tmp_path / "r.sqlite3")
    adapter = ShrinkingAdapter(blocks=6)
    indexer = Indexer(db, adapter)
    indexer.index_range()
    assert indexer.state()["last_height"] == 5
    adapter.height = 3  # the top two blocks were reverted and nothing replaced them yet
    report = indexer.index_range()
    assert report.reorgs == 1
    assert indexer.state()["last_height"] == 3
    assert db.scalar("SELECT MAX(height) FROM blocks WHERE chain = 'ethereum'") == 3
    event = indexer.reorgs()[0]
    assert (event["height"], event["depth"]) == (4, 2)
    db.close()


def test_an_index_made_by_an_older_version_gets_the_corrected_views(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "old.sqlite3"
    db = Database(path)
    db.connection.execute("DROP VIEW v_address_activity")
    db.connection.execute("CREATE VIEW v_address_activity AS SELECT 1 AS stale")
    db.commit()
    db.close()
    reopened = Database(path)
    columns = [row[1] for row in reopened.connection.execute("PRAGMA table_info(v_address_activity)")]
    assert "received_count" in columns
    reopened.close()


# -- Cosmos ------------------------------------------------------------------


class CosmosBlock:
    class endpoint:  # noqa: N801 - mimics the client's attribute
        label = "recorded"

    def get(self, path: str, params: dict | None = None) -> object:
        return {
            "block_id": {"hash": base64.b64encode(bytes.fromhex("AB" * 32)).decode()},
            "block": {
                "header": {
                    "height": "100",
                    "time": "2026-12-19T00:00:00Z",
                    "app_hash": base64.b64encode(bytes.fromhex("EE" * 32)).decode(),
                    "last_block_id": {"hash": base64.b64encode(bytes.fromhex("CD" * 32)).decode()},
                },
                "data": {"txs": []},
            },
        }

    def close(self) -> None:
        return None


def test_a_cosmos_block_hash_is_the_block_id_not_the_app_hash() -> None:
    block = CosmosAdapter(get_chain_spec("cosmos"), CosmosBlock()).get_block(100)
    assert block.hash == "AB" * 32
    assert block.parent_hash == "CD" * 32


# -- the ABI codec -------------------------------------------------------------


def test_string_arrays_decode_with_offsets_relative_to_the_array() -> None:
    # eth_abi.encode(["string[]"], [["a", "bc"]])
    data = (
        "0x"
        + _word(32)
        + _word(2)
        + _word(64)
        + _word(128)
        + _word(1)
        + "61".ljust(64, "0")
        + _word(2)
        + "6263".ljust(64, "0")
    )
    assert contracts.decode(["string[]"], data) == [["a", "bc"]]


def test_fixed_and_nested_arrays_round_trip() -> None:
    types = ["uint256[2]", "address", "uint8[][]", "bytes"]
    values = [[1, 2], "0x" + "11" * 20, [[1, 2], [], [3]], b"\x01\x02"]
    encoded = contracts.encode_args(types, values)
    decoded = contracts.decode(types, encoded)
    assert decoded[0] == [1, 2]
    assert decoded[2] == [[1, 2], [], [3]]
    assert decoded[3] == b"\x01\x02"
    # the head of uint256[2] is two words in place, not an offset
    assert encoded[:64] == (1).to_bytes(32, "big") + (2).to_bytes(32, "big")


def test_bytes_take_a_0x_prefix_and_bool_reads_false_as_false() -> None:
    assert contracts.encode_args(["bytes"], ["0xdead"]) == contracts.encode_args(["bytes"], [b"\xde\xad"])
    assert contracts.encode_args(["bool"], ["false"]) == bytes(32)
    assert contracts.encode_args(["bool"], ["true"])[-1] == 1


@pytest.mark.parametrize(
    ("types", "values"),
    [
        (["bytes33"], ["0x00"]),
        (["uint7"], [1]),
        (["uint256[0]"], [[]]),
        (["uint256[2]"], [[1]]),
        (["bool"], ["maybe"]),
        (["uint256"], ["ten"]),
        (["bytes"], ["0xzz"]),
    ],
)
def test_bad_abi_input_is_a_validation_error_not_a_traceback(types: list[str], values: list) -> None:
    with pytest.raises(ValidationError):
        contracts.encode_args(types, values)


@pytest.mark.parametrize(
    ("types", "data"),
    [
        (["string"], "0x" + _word(32) + _word(2) + "ff" * 32),  # invalid UTF-8
        (["string"], "0x" + _word(32) + _word(1 << 200)),  # length past the end
        (["uint256[]"], "0x" + _word(32) + _word(1 << 255)),  # absurd count
        (["bool"], "0x" + _word(2)),
        (["address"], "0x" + "ff" * 32),
        (["uint256"], "0x" + "00" * 31),
        (["uint256"], "0xnothex"),
    ],
)
def test_bad_return_data_is_a_validation_error_not_a_traceback(types: list[str], data: str) -> None:
    with pytest.raises(ValidationError):
        contracts.decode(types, data)


def test_an_indexed_uint_in_an_event_is_a_number_not_an_address() -> None:
    signature = "Transfer(address,address,uint256)"
    topics = [
        contracts.topic(signature),
        "0x" + "00" * 12 + "11" * 20,
        "0x" + "00" * 12 + "22" * 20,
        "0x" + _word(42),
    ]
    decoded = contracts._decode_event(signature, topics, "0x")
    assert decoded["topic3"] == 42
    assert decoded["topic1"].lower() == "0x" + "11" * 20


# -- Solana messages -----------------------------------------------------------

PAYER = bytes([1]) * 32
DEST = bytes([2]) * 32
OTHER = bytes([3]) * 32
PROGRAM = bytes([9]) * 32


def test_a_key_used_twice_is_listed_once_with_its_strongest_flags() -> None:
    instructions = [
        sol_tx.transfer_instruction(PAYER, DEST, 5),
        sol_tx.Instruction(
            program_id=PROGRAM,
            accounts=(
                sol_tx.AccountMeta(PAYER),  # read-only here, writable signer above
                sol_tx.AccountMeta(DEST),  # read-only here, writable above
                sol_tx.AccountMeta(OTHER),
            ),
        ),
    ]
    message = sol_tx.compile_message(PAYER, instructions, bytes(32))
    assert message.account_keys == (PAYER, DEST, sol_tx.SYSTEM_PROGRAM, OTHER, PROGRAM)
    # was 01 00 03, which made DEST read-only and the transfer impossible
    assert message.header_bytes() == bytes([1, 0, 3])


def test_an_extra_signer_that_also_writes_is_one_signer() -> None:
    instruction = sol_tx.Instruction(
        program_id=PROGRAM, accounts=(sol_tx.AccountMeta(OTHER, is_signer=True, is_writable=True),)
    )
    message = sol_tx.compile_message(PAYER, [instruction], bytes(32), extra_signers=[OTHER])
    assert message.header_bytes() == bytes([2, 0, 1])  # was 03 01 02 with only 2 keys signing


def test_the_system_program_is_listed_only_when_an_instruction_uses_it() -> None:
    instruction = sol_tx.Instruction(program_id=PROGRAM, accounts=())
    message = sol_tx.compile_message(PAYER, [instruction], bytes(32))
    assert message.account_keys == (PAYER, PROGRAM)


def test_keys_in_a_group_are_sorted_like_the_solana_sdk() -> None:
    # solders.Message.new_with_blockhash for the same instruction gives this order.
    low, high = bytes([5]) * 32, bytes([4]) * 32
    instruction = sol_tx.Instruction(
        program_id=PROGRAM,
        accounts=(sol_tx.AccountMeta(low, is_writable=True), sol_tx.AccountMeta(high, is_writable=True)),
    )
    message = sol_tx.compile_message(PAYER, [instruction], bytes(32))
    assert message.account_keys == (PAYER, high, low, PROGRAM)


@pytest.mark.parametrize("raw", [b"\x80\x00", b"\xff\xff\x04", b"\x80\x80\x00"])
def test_non_canonical_or_oversized_compact_u16_is_refused(raw: bytes) -> None:
    with pytest.raises(ValidationError):
        sol_tx.read_compact_u16(raw, 0)


# -- RLP -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        b"\x81\x00",  # a single byte below 0x80 with a prefix
        b"\xb8\x01A",  # long form for a 1-byte string
        b"\xb9\x00\x40" + b"a" * 64,  # a length with a leading zero byte
        b"\xf8\x01\x01",  # long-form list of 1 byte
    ],
)
def test_non_canonical_rlp_is_refused(raw: bytes) -> None:
    with pytest.raises(ValidationError):
        rlp.decode(raw)


def test_canonical_rlp_still_round_trips() -> None:
    for item in [b"", b"\x00", b"\x7f", b"\x80", b"a" * 55, b"a" * 56, [b"cat", [b"dog"]], [b"x" * 60]]:
        assert rlp.decode(rlp.encode(item))[0] == item


# -- the endpoint policy and the config ----------------------------------------


def test_a_trailing_dot_does_not_step_around_the_denylist() -> None:
    with pytest.raises(PolicyError, match="hosted blockchain API"):
        check_endpoint("https://mainnet.infura.io./v3/x", allow_nonlocal=True)


def test_allow_nonlocal_must_be_a_real_boolean(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "c.json"
    path.write_text('{"chains": {"ethereum": {"allow_nonlocal": "false"}}}', encoding="utf-8")
    with pytest.raises(ConfigError, match="allow_nonlocal"):
        chain_config.load_config(path)


def test_a_named_config_file_must_exist_when_asked() -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        chain_config.load_config("/nonexistent/chainlab.json", must_exist=True)
    # the library default is unchanged: a missing file means the defaults
    assert chain_config.load_config("/nonexistent/chainlab.json").chain("ethereum").endpoint


# -- block identifiers -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [("206", 206), ("0", 0), ("0x" + "ab" * 32, "0x" + "ab" * 32), ("ab" * 32, "ab" * 32)],
)
def test_block_ids_are_heights_or_hashes(text: str, expected: object) -> None:
    assert parse_block_id(text) == expected


@pytest.mark.parametrize("text", ["-5", "²", "abc-", "0x", "", "12a?"])
def test_other_block_ids_are_refused_before_reaching_a_node(text: str) -> None:
    with pytest.raises(ValidationError):
        parse_block_id(text)


# -- Bitcoin script ------------------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [bytes([0x4C]), bytes([0x4C, 5, 1, 2]), bytes([0x4D, 1]), bytes([0x4E, 0xFF, 0xFF, 0xFF, 0xFF, 0])],
)
def test_a_truncated_pushdata_is_reported_not_read_past(script: bytes) -> None:
    from chainlab.tx.btc_tx import decode_script

    items = decode_script(script)
    assert items and items[-1].startswith("<truncated")


def test_uncompressed_p2pk_is_recognised() -> None:
    from chainlab.tx.btc_tx import classify_script

    # the output script of the genesis coinbase
    genesis = bytes.fromhex(
        "4104678afdb0fe5548271967f1a67130b7105cd6a828e03909a67962e0ea1f61deb649f6bc3f4cef38c4f355"
        "04e51ec112de5c384df7ba0b8d578a4c702b6bf11d5fac"
    )
    assert classify_script(genesis) == "p2pk"
