"""Token decoding and indexing: ERC-20, ERC-721, ERC-1155 and SPL.

The EVM side is tested against the event shapes the standards define, built
here byte for byte, so a wrong topic hash or a wrong word offset fails the
test. The SPL side uses the jsonParsed shapes the token program emits.
"""

from __future__ import annotations

import pathlib

import pytest

from chainlab.adapters.base import BlockBundle
from chainlab.indexer import analysis
from chainlab.indexer.db import Database
from chainlab.indexer.indexer import Indexer
from chainlab.tokens import (
    ERC20,
    ERC721,
    ERC1155,
    SPL_NFT,
    SPL_TOKEN,
    TRANSFER,
    TRANSFER_BATCH,
    TRANSFER_SINGLE,
    TokenInfo,
    classify_log,
    spl_transfers_from_instructions,
    standard_from_interface_ids,
)
from tests.support import FakeAdapter

TOKEN = "0x" + "aa" * 20
COLLECTION = "0x" + "bb" * 20
MULTI = "0x" + "cc" * 20
ALICE = "0x" + "11" * 20
BOB = "0x" + "22" * 20
CAROL = "0x" + "33" * 20
ZERO = "0x" + "00" * 20


def word(value: int) -> str:
    return value.to_bytes(32, "big").hex()


def topic_address(address: str) -> str:
    return "0x" + "00" * 12 + address[2:]


def uint_array(values: list[int]) -> str:
    return word(len(values)) + "".join(word(value) for value in values)


def encode_batch(ids: list[int], values: list[int]) -> str:
    """abi.encode(uint256[] ids, uint256[] values), the TransferBatch payload."""
    ids_blob = uint_array(ids)
    values_blob = uint_array(values)
    ids_offset = 64
    values_offset = ids_offset + len(ids_blob) // 2
    return "0x" + word(ids_offset) + word(values_offset) + ids_blob + values_blob


# -- the decoder -------------------------------------------------------------


def test_erc20_transfer_is_three_topics_and_the_amount_in_data() -> None:
    (transfer,) = classify_log(
        txid="0x1",
        log_index=0,
        address=TOKEN,
        topics=(TRANSFER, topic_address(ALICE), topic_address(BOB)),
        data="0x" + word(10**18),
    )
    assert transfer.standard == ERC20
    assert (transfer.from_address, transfer.to_address) == (ALICE, BOB)
    assert transfer.amount == str(10**18)
    assert transfer.token_id is None
    assert not transfer.is_mint and not transfer.is_burn


def test_erc721_transfer_is_four_topics_and_the_id_is_indexed() -> None:
    (transfer,) = classify_log(
        txid="0x2",
        log_index=3,
        address=COLLECTION,
        topics=(TRANSFER, topic_address(ALICE), topic_address(BOB), "0x" + word(7)),
        data="0x",
    )
    assert transfer.standard == ERC721
    assert transfer.token_id == "7"
    assert transfer.amount == "1"
    assert transfer.log_index == 3


def test_a_mint_and_a_burn_are_visible_as_such() -> None:
    mint = classify_log(
        txid="0x3",
        log_index=0,
        address=COLLECTION,
        topics=(TRANSFER, topic_address(ZERO), topic_address(ALICE), "0x" + word(1)),
        data="0x",
    )[0]
    burn = classify_log(
        txid="0x4",
        log_index=0,
        address=TOKEN,
        topics=(TRANSFER, topic_address(ALICE), topic_address(ZERO)),
        data="0x" + word(5),
    )[0]
    assert mint.is_mint and not mint.is_burn
    assert burn.is_burn and not burn.is_mint


def test_erc1155_single_carries_the_id_and_the_amount() -> None:
    (transfer,) = classify_log(
        txid="0x5",
        log_index=1,
        address=MULTI,
        topics=(TRANSFER_SINGLE, topic_address(ALICE), topic_address(ALICE), topic_address(BOB)),
        data="0x" + word(5) + word(3),
    )
    assert transfer.standard == ERC1155
    assert (transfer.token_id, transfer.amount) == ("5", "3")
    # The first topic argument of TransferSingle is the operator, not a party.
    assert (transfer.from_address, transfer.to_address) == (ALICE, BOB)


def test_erc1155_batch_becomes_one_transfer_per_id_in_order() -> None:
    transfers = classify_log(
        txid="0x6",
        log_index=2,
        address=MULTI,
        topics=(TRANSFER_BATCH, topic_address(ALICE), topic_address(ALICE), topic_address(CAROL)),
        data=encode_batch([1, 2, 9], [10, 20, 30]),
    )
    assert [(item.token_id, item.amount, item.sub_index) for item in transfers] == [
        ("1", "10", 0),
        ("2", "20", 1),
        ("9", "30", 2),
    ]
    assert {item.to_address for item in transfers} == {CAROL}


def test_other_events_and_malformed_data_are_not_transfers() -> None:
    assert (
        classify_log(
            txid="0x7",
            log_index=0,
            address=TOKEN,
            topics=("0x" + "ab" * 32, topic_address(ALICE), topic_address(BOB)),
            data="0x" + word(1),
        )
        == []
    )
    # A Transfer event whose data is too short to hold an amount.
    assert (
        classify_log(
            txid="0x8",
            log_index=0,
            address=TOKEN,
            topics=(TRANSFER, topic_address(ALICE), topic_address(BOB)),
            data="0x",
        )
        == []
    )
    # A batch whose two arrays disagree in length.
    broken = "0x" + word(64) + word(64 + 32 * 3) + uint_array([1, 2]) + uint_array([5])
    assert (
        classify_log(
            txid="0x9",
            log_index=0,
            address=MULTI,
            topics=(TRANSFER_BATCH, topic_address(ALICE), topic_address(ALICE), topic_address(BOB)),
            data=broken,
        )
        == []
    )


def test_erc165_answers_choose_the_standard_and_decimals_is_the_fallback() -> None:
    from chainlab.tokens import ERC165_ID, ERC721_ID, ERC1155_ID

    assert standard_from_interface_ids({ERC1155_ID: True}) == ERC1155
    assert standard_from_interface_ids({ERC721_ID: True}) == ERC721
    assert standard_from_interface_ids({ERC165_ID: True}, decimals=18) == ERC20
    assert standard_from_interface_ids({}) == "unknown"


# -- SPL ---------------------------------------------------------------------


def test_spl_transfer_checked_and_transfer_are_both_understood() -> None:
    instructions = [
        {
            "program": "spl-token",
            "programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            "parsed": {
                "type": "transferChecked",
                "info": {
                    "mint": "So11111111111111111111111111111111111111112",
                    "source": "Source111",
                    "destination": "Dest111",
                    "authority": "Owner111",
                    "tokenAmount": {"amount": "250", "decimals": 6},
                },
            },
        },
        {
            "program": "spl-token",
            "programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            "parsed": {
                "type": "transfer",
                "info": {"source": "Source222", "destination": "Dest222", "amount": "7"},
            },
        },
        {
            "program": "system",
            "parsed": {"type": "transfer", "info": {"source": "A", "destination": "B", "lamports": 1}},
        },
        {"program": "spl-token", "parsed": {"type": "mintTo", "info": {"amount": "9"}}},
    ]
    transfers = spl_transfers_from_instructions(instructions)
    assert [(item.mint, item.amount) for item in transfers] == [
        ("So11111111111111111111111111111111111111112", "250"),
        (None, "7"),
    ]
    assert transfers[0].source == "Source111" and transfers[0].destination == "Dest111"
    # The instruction position is kept, so two movements in one transaction do
    # not collide on (txid, log_index).
    assert [item.instruction_index for item in transfers] == [0, 1]


# -- the indexer -------------------------------------------------------------


class TokenFakeAdapter(FakeAdapter):
    """Blocks that carry one movement of each standard."""

    def block_bundle(self, height: int) -> BlockBundle:
        bundle = super().block_bundle(height)
        transfers: list = []
        if height == 1:
            transfers = [
                *classify_log(
                    txid=f"0xtx{height}",
                    log_index=0,
                    address=TOKEN,
                    topics=(TRANSFER, topic_address(ALICE), topic_address(BOB)),
                    data="0x" + word(1000),
                ),
                *classify_log(
                    txid=f"0xtx{height}",
                    log_index=1,
                    address=COLLECTION,
                    topics=(TRANSFER, topic_address(ZERO), topic_address(BOB), "0x" + word(1)),
                    data="0x",
                ),
                *classify_log(
                    txid=f"0xtx{height}",
                    log_index=2,
                    address=MULTI,
                    topics=(
                        TRANSFER_SINGLE,
                        topic_address(ALICE),
                        topic_address(ALICE),
                        topic_address(BOB),
                    ),
                    data="0x" + word(5) + word(3),
                ),
            ]
        elif height == 2 and (self.fork_height is None or height < self.fork_height):
            transfers = [
                *classify_log(
                    txid=f"0xtx{height}",
                    log_index=0,
                    address=COLLECTION,
                    topics=(TRANSFER, topic_address(BOB), topic_address(CAROL), "0x" + word(1)),
                    data="0x",
                ),
                *classify_log(
                    txid=f"0xtx{height}",
                    log_index=1,
                    address=MULTI,
                    topics=(
                        TRANSFER_BATCH,
                        topic_address(BOB),
                        topic_address(BOB),
                        topic_address(CAROL),
                    ),
                    data=encode_batch([1, 2], [10, 20]),
                ),
            ]
        return BlockBundle(
            block=bundle.block,
            transactions=bundle.transactions,
            logs=bundle.logs,
            token_transfers=tuple(transfers),
        )

    def token_metadata(self, address: str) -> TokenInfo | None:
        catalogue = {
            TOKEN: TokenInfo(address=TOKEN, standard=ERC20, symbol="TST", decimals=18, total_supply="1000"),
            COLLECTION: TokenInfo(address=COLLECTION, standard=ERC721, symbol="NFT", decimals=0),
            MULTI: TokenInfo(address=MULTI, standard=ERC1155, symbol="MULTI", decimals=0),
        }
        return catalogue.get(address.lower())


@pytest.fixture
def token_db(tmp_path: pathlib.Path) -> Database:
    db = Database(tmp_path / "tokens.sqlite3")
    indexer = Indexer(db, TokenFakeAdapter(blocks=3))
    indexer.index_range()
    return db


def test_every_standard_lands_in_the_index_with_its_metadata(token_db: Database) -> None:
    rows = token_db.query("SELECT * FROM token_transfers ORDER BY height, log_index, sub_index")
    assert [(row["standard"], row["token_id"], row["amount"]) for row in rows] == [
        (ERC20, None, "1000"),
        (ERC721, "1", "1"),
        (ERC1155, "5", "3"),
        (ERC721, "1", "1"),
        (ERC1155, "1", "10"),
        (ERC1155, "2", "20"),
    ]
    registry = {row["address"]: row for row in token_db.query("SELECT * FROM tokens")}
    assert registry[TOKEN]["standard"] == ERC20 and registry[TOKEN]["decimals"] == 18
    assert registry[COLLECTION]["standard"] == ERC721
    assert registry[MULTI]["standard"] == ERC1155


def test_the_same_log_can_hold_several_transfers(token_db: Database) -> None:
    batch = token_db.query(
        "SELECT * FROM token_transfers WHERE standard = ? ORDER BY height, log_index, sub_index",
        (ERC1155,),
    )
    assert [(row["height"], row["log_index"], row["sub_index"]) for row in batch] == [
        (1, 2, 0),
        (2, 1, 0),
        (2, 1, 1),
    ]
    # Two rows share a log; the primary key keeps them apart.
    assert token_db.scalar(
        "SELECT COUNT(*) FROM token_transfers WHERE txid = '0xtx2' AND log_index = 1"
    ) == 2


def test_nft_ownership_follows_the_newest_transfer(token_db: Database) -> None:
    owners = analysis.nft_owners(token_db, "ethereum", COLLECTION)
    assert [(row["token_id"], row["owner"]) for row in owners["tokens"]] == [("1", CAROL)]
    single = analysis.nft_owners(token_db, "ethereum", COLLECTION, token_id="1")
    assert single["tokens"][0]["owner"] == CAROL


def test_balances_are_exact_integers_per_holder_and_id(token_db: Database) -> None:
    fungible = analysis.token_balances(token_db, "ethereum", TOKEN)
    assert fungible["holders"] == [
        {"address": BOB, "token_id": None, "balance": "1000"},
        {"address": ALICE, "token_id": None, "balance": "-1000"},
    ]
    multi = analysis.token_balances(token_db, "ethereum", MULTI)
    by_holder = {(item["address"], item["token_id"]): item["balance"] for item in multi["holders"]}
    assert by_holder[(BOB, "5")] == "3"
    assert by_holder[(CAROL, "1")] == "10"
    assert by_holder[(CAROL, "2")] == "20"
    assert by_holder[(BOB, "1")] == "-10"


def test_transfer_history_can_be_asked_per_token_holder_or_id(token_db: Database) -> None:
    per_token = analysis.token_transfers(token_db, "ethereum", token=COLLECTION)
    assert [row["from_address"] for row in per_token] == [BOB, ZERO]
    per_holder = analysis.token_transfers(token_db, "ethereum", address=CAROL)
    assert len(per_holder) == 3  # the ERC-721 transfer and both batch rows
    per_id = analysis.token_transfers(token_db, "ethereum", token=MULTI, token_id="2")
    assert [(row["amount"], row["to_address"]) for row in per_id] == [("20", CAROL)]


def test_a_reorg_takes_the_orphaned_token_rows_with_it(tmp_path: pathlib.Path) -> None:
    adapter = TokenFakeAdapter(blocks=3)
    db = Database(tmp_path / "reorg-tokens.sqlite3")
    indexer = Indexer(db, adapter)
    indexer.index_range()
    before = db.scalar("SELECT COUNT(*) FROM token_transfers")
    adapter.fork(2, new_height=2)
    indexer.index_range()
    # The replacement block 2 carries no transfers, so only block 1's three
    # survive: the orphaned rows went with the block they came from.
    assert db.scalar("SELECT COUNT(*) FROM token_transfers") == 3
    assert before == 6
    assert db.scalar("SELECT COUNT(*) FROM token_transfers WHERE height = 2") == 0


def test_a_token_that_will_not_answer_is_recorded_as_unknown(tmp_path: pathlib.Path) -> None:
    class Silent(TokenFakeAdapter):
        def token_metadata(self, address: str) -> TokenInfo | None:
            return None

    db = Database(tmp_path / "silent.sqlite3")
    Indexer(db, Silent(blocks=2)).index_range()
    row = db.query("SELECT * FROM tokens WHERE address = ?", (TOKEN,))[0]
    assert row["standard"] == "unknown"
    assert row["symbol"] is None
    assert db.scalar("SELECT COUNT(*) FROM token_transfers") == 3


def test_spl_metadata_calls_a_zero_decimal_single_supply_mint_an_nft() -> None:
    from chainlab.adapters.solana import SolanaAdapter
    from chainlab.chains import get_chain_spec
    from tests.support import RecordedClient

    client = RecordedClient(
        {
            "calls": [
                {
                    "method": "getAccountInfo",
                    "params": [
                        "Mint1111111111111111111111111111111111111111",
                        {"encoding": "jsonParsed"},
                    ],
                    "result": {
                        "value": {
                            "data": {
                                "program": "spl-token",
                                "parsed": {
                                    "type": "mint",
                                    "info": {
                                        "decimals": 0,
                                        "supply": "1",
                                        "mintAuthority": None,
                                        "isInitialized": True,
                                    },
                                },
                            }
                        }
                    },
                }
            ]
        }
    )
    adapter = SolanaAdapter(get_chain_spec("solana"), client)
    info = adapter.token_metadata("Mint1111111111111111111111111111111111111111")
    assert info is not None
    assert info.standard == SPL_NFT
    assert info.decimals == 0
    assert "Metaplex" in info.extra["note"]


def test_spl_transfers_reach_the_bundle_from_a_parsed_block() -> None:
    from chainlab.adapters.solana import SolanaAdapter
    from chainlab.chains import get_chain_spec
    from tests.support import RecordedClient

    block = {
        "blockhash": "BlockHash111",
        "previousBlockhash": "BlockHash000",
        "blockTime": 1_700_000_000,
        "transactions": [
            {
                "transaction": {
                    "signatures": ["Sig111"],
                    "message": {
                        "accountKeys": [{"pubkey": "Owner111"}],
                        "instructions": [
                            {
                                "program": "spl-token",
                                "parsed": {
                                    "type": "transferChecked",
                                    "info": {
                                        "mint": "Mint111",
                                        "source": "Source111",
                                        "destination": "Dest111",
                                        "authority": "Owner111",
                                        "tokenAmount": {"amount": "42", "decimals": 6},
                                    },
                                },
                            }
                        ],
                    },
                },
                "meta": {
                    "fee": 5000,
                    "err": None,
                    "logMessages": [],
                    "innerInstructions": [
                        {
                            "index": 0,
                            "instructions": [
                                {
                                    "program": "spl-token",
                                    "parsed": {
                                        "type": "transfer",
                                        "info": {
                                            "source": "Source222",
                                            "destination": "Dest222",
                                            "amount": "9",
                                        },
                                    },
                                }
                            ],
                        }
                    ],
                },
            }
        ],
    }
    client = RecordedClient(
        {
            "calls": [
                {
                    "method": "getBlock",
                    "params": [
                        10,
                        {
                            "encoding": "jsonParsed",
                            "transactionDetails": "full",
                            "rewards": False,
                            "maxSupportedTransactionVersion": 0,
                        },
                    ],
                    "result": block,
                }
            ]
        }
    )
    bundle = SolanaAdapter(get_chain_spec("solana"), client).block_bundle(10)
    assert [(item.token, item.amount) for item in bundle.token_transfers] == [
        ("Mint111", "42"),
        ("", "9"),  # a bare transfer carries no mint, so the index skips it
    ]
    assert all(item.standard == SPL_TOKEN for item in bundle.token_transfers)
