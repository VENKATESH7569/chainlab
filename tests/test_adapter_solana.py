"""The Solana adapter against recorded JSON-RPC payloads (no node needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from chainlab.adapters.solana import SolanaAdapter
from chainlab.chains import get_chain_spec
from chainlab.errors import ValidationError
from tests.support import RecordedClient

FIXTURE = Path(__file__).parent / "fixtures" / "solana" / "localnet.json"


@pytest.fixture
def adapter() -> SolanaAdapter:
    return SolanaAdapter(get_chain_spec("solana"), RecordedClient.from_file(str(FIXTURE)))


def test_status(adapter: SolanaAdapter) -> None:
    status = adapter.status()
    assert status["slot"] == 40
    assert status["height"] == 40
    assert status["version"] == "2.1.13"


def test_balance(adapter: SolanaAdapter) -> None:
    balance = adapter.get_balance("FAe4sisG95oZ42w7buUn5qEE4TAnfTTFPiguZUHmhiF")
    assert balance.amount == 4_998_995_000
    assert balance.note.startswith("4.998995")


def test_block(adapter: SolanaAdapter) -> None:
    block = adapter.get_block(40)
    assert block.height == 40
    assert block.tx_count == 1
    assert len(block.txids) == 1


def test_transaction(adapter: SolanaAdapter) -> None:
    signature = adapter.get_block(40).txids[0]
    transaction = adapter.get_transaction(signature)
    assert transaction.status == "confirmed"
    assert transaction.fee == 5000
    assert transaction.from_address == "FAe4sisG95oZ42w7buUn5qEE4TAnfTTFPiguZUHmhiF"


def test_history_reads_direction_from_the_balance_delta(adapter: SolanaAdapter) -> None:
    entries = adapter.get_history("FAe4sisG95oZ42w7buUn5qEE4TAnfTTFPiguZUHmhiF", limit=10)
    assert len(entries) == 1
    assert entries[0].direction == "out"
    assert entries[0].counterparty == "3JF3sEqM796hk5WFqA6EtmEwJQ9quALszsfJyvXNQKy3"
    assert entries[0].amount == 1_005_000


def test_block_bundle_normalises_a_system_transfer(adapter: SolanaAdapter) -> None:
    bundle = adapter.block_bundle(40)
    assert bundle.block.height == 40
    assert len(bundle.transactions) == 1
    transfer = bundle.transactions[0]
    assert transfer.value == 1_000_000
    assert transfer.outputs == (("3JF3sEqM796hk5WFqA6EtmEwJQ9quALszsfJyvXNQKy3", 1_000_000),)
    assert transfer.status == "confirmed"


def test_account_info(adapter: SolanaAdapter) -> None:
    info = adapter.get_account_info("3JF3sEqM796hk5WFqA6EtmEwJQ9quALszsfJyvXNQKy3")
    assert info["lamports"] == 1_000_000


def test_token_accounts(adapter: SolanaAdapter) -> None:
    assert adapter.get_token_accounts("FAe4sisG95oZ42w7buUn5qEE4TAnfTTFPiguZUHmhiF") == []


def test_missing_block_is_reported() -> None:
    client = RecordedClient(
        {
            "calls": [
                {
                    "method": "getBlock",
                    "params": [
                        999,
                        {
                            "encoding": "json",
                            "transactionDetails": "signatures",
                            "rewards": False,
                            "maxSupportedTransactionVersion": 0,
                        },
                    ],
                    "result": None,
                }
            ]
        }
    )
    adapter = SolanaAdapter(get_chain_spec("solana"), client)
    with pytest.raises(ValidationError):
        adapter.get_block(999)


def test_bad_address_is_refused(adapter: SolanaAdapter) -> None:
    with pytest.raises(ValidationError):
        adapter.get_balance("0xnotasolanaaddress")


def test_capabilities_are_declared(adapter: SolanaAdapter) -> None:
    capabilities = adapter.capabilities()
    assert "programs" in capabilities
    assert "not EVM contracts" in capabilities["programs"]
