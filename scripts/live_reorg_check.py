"""Prove the indexer corrects itself after a real reorg, on real devnets.

Two chains, two genuine reorgs:

* **EVM (anvil)**: index the devnet, take an `evm_snapshot`, send a transaction,
  index again, then `evm_revert` and send a different transaction. The block at
  that height comes back with a different hash and different contents, which is
  exactly what a reorg looks like to an indexer.
* **Bitcoin (regtest)**: index the chain, `invalidateblock` the tip, mine a
  different block on the same parent. The node reorgs; the old block and its
  coinbase are orphaned.

Both are real node behaviour, not a fake adapter. Run with both nodes up:

    anvil --port 8545 --chain-id 31337 &
    bitcoind -regtest -datadir=/tmp/btcreg -txidindex=1 -txindex=1 \\
        -rpcuser=dev -rpcpassword=dev -rpcport=18443 -fallbackfee=0.0002 -daemon
    python scripts/live_reorg_check.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab.adapters.bitcoin import BitcoinAdapter
from chainlab.adapters.evm import EvmAdapter
from chainlab.chains import get_chain_spec
from chainlab.config import ChainConfig
from chainlab.crypto import keys as devkeys
from chainlab.indexer import Database, Indexer

ANVIL_KEY = int("ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80", 16)
ANVIL_KEY_2 = int("59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d", 16)
SENDER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


def evm_reorg() -> dict:
    from chainlab.tx.evm_tx import DynamicFeeTransaction, address_to_bytes

    adapter = EvmAdapter.from_config(
        get_chain_spec("ethereum"),
        ChainConfig(
            key="ethereum",
            endpoint=os.environ.get("CHAINLAB_ETHEREUM_ENDPOINT", "http://127.0.0.1:8545"),
        ),
    )
    db = Database(pathlib.Path(tempfile.mkdtemp()) / "evm-reorg.sqlite3")
    indexer = Indexer(db, adapter)
    first = indexer.index_range()
    report: dict = {"initial": first.as_dict()}

    snapshot = adapter.client.call("evm_snapshot")
    nonce = adapter.get_nonce(SENDER)
    tx_a = DynamicFeeTransaction(
        chain_id=adapter.chain_id(),
        nonce=nonce,
        max_priority_fee_per_gas=10**9,
        max_fee_per_gas=3 * 10**9,
        gas=21000,
        to=address_to_bytes("0x" + "22" * 20),
        value=1,
    ).sign(ANVIL_KEY)
    txid_a = adapter.broadcast_transaction(tx_a)
    adapter.client.call("anvil_mine", 1)
    after_a = indexer.index_range()
    height = adapter.get_block_height()
    hash_a = db.query("SELECT hash FROM blocks WHERE height = ?", (height,))[0]["hash"]
    report["fork_a"] = {
        "height": height,
        "hash": hash_a,
        "txid": txid_a,
        "indexed": after_a.as_dict(),
        "tx_present": db.scalar(
            "SELECT COUNT(*) FROM transactions WHERE chain = 'ethereum' AND txid = ?", (txid_a,)
        ),
    }

    # Rewind the devnet to the snapshot and build a different block at the same
    # height: the node's chain now disagrees with what the index stored.
    #
    # The replacement transaction is signed by the same account as the first
    # one, with a nonce read after the revert. Signing it with a second account
    # while reusing the first account's nonce produced a queued transaction that
    # never mined: the chain came back shorter than the index, and the height
    # assertion below is what catches that instead of an IndexError three lines
    # later.
    adapter.client.call("evm_revert", snapshot)
    nonce_b = adapter.get_nonce(SENDER)
    tx_b = DynamicFeeTransaction(
        chain_id=adapter.chain_id(),
        nonce=nonce_b,
        max_priority_fee_per_gas=2 * 10**9,
        max_fee_per_gas=4 * 10**9,
        gas=21000,
        to=address_to_bytes("0x" + "33" * 20),
        value=2,
    ).sign(ANVIL_KEY)
    txid_b = adapter.broadcast_transaction(tx_b)
    adapter.client.call("anvil_mine", 1)
    after_b = indexer.index_range()
    rebuilt_height = adapter.get_block_height()
    if rebuilt_height != height:
        raise AssertionError(
            f"ethereum: the replacement chain is at height {rebuilt_height}, expected {height}; "
            f"tx {txid_b} may not have mined (nonce {nonce_b})"
        )
    row = db.query("SELECT hash FROM blocks WHERE height = ?", (height,))
    if not row:
        raise AssertionError(
            f"ethereum: the index has no block at height {height} after indexing to "
            f"{after_b.to_height}; the node is at {rebuilt_height}"
        )
    hash_b = row[0]["hash"]
    report["fork_b"] = {
        "height": height,
        "hash": hash_b,
        "txid": txid_b,
        "indexed": after_b.as_dict(),
        "old_tx_present": db.scalar(
            "SELECT COUNT(*) FROM transactions WHERE chain = 'ethereum' AND txid = ?", (txid_a,)
        ),
        "new_tx_present": db.scalar(
            "SELECT COUNT(*) FROM transactions WHERE chain = 'ethereum' AND txid = ?", (txid_b,)
        ),
        "hash_changed": hash_a != hash_b,
        "reorgs": indexer.reorgs(),
    }
    db.close()
    return report


def bitcoin_reorg() -> dict:
    adapter = BitcoinAdapter.from_config(
        get_chain_spec("bitcoin"),
        ChainConfig(
            key="bitcoin",
            endpoint=os.environ.get("CHAINLAB_BITCOIN_ENDPOINT", "http://127.0.0.1:18443"),
            username=os.environ.get("CHAINLAB_BITCOIN_USERNAME", "dev"),
            password=os.environ.get("CHAINLAB_BITCOIN_PASSWORD", "dev"),
        ),
    )
    # No wallet: `generatetoaddress` takes any address, so the miner address is
    # derived from chainlab's own keys. Asking a node with no wallet (or with
    # several loaded, which is what a previous check leaves behind) for
    # getnewaddress fails with "Wallet file not specified", which is a property
    # of the node's wallet state, not of the reorg being tested.
    miner = devkeys.generate("bitcoin", network="regtest").address
    if adapter.get_block_height() < 101:
        adapter.client.call("generatetoaddress", 101, miner)

    db = Database(pathlib.Path(tempfile.mkdtemp()) / "btc-reorg.sqlite3")
    indexer = Indexer(db, adapter)
    first = indexer.index_range()
    tip_height = adapter.get_block_height()
    old_tip = adapter.get_block_hash(tip_height)
    old_tx = db.query(
        "SELECT txid FROM transactions WHERE chain = 'bitcoin' AND height = ?", (tip_height,)
    )[0]["txid"]
    report: dict = {
        "initial": first.as_dict(),
        "old_tip": {"height": tip_height, "hash": old_tip, "coinbase": old_tx},
    }

    # Abandon the tip and mine a different block on the same parent.
    adapter.client.call("invalidateblock", old_tip)
    other_miner = devkeys.generate("bitcoin", network="regtest").address
    adapter.client.call("generatetoaddress", 1, other_miner)
    new_tip = adapter.get_block_hash(tip_height)
    after = indexer.index_range()
    new_tx = db.query(
        "SELECT txid FROM transactions WHERE chain = 'bitcoin' AND height = ?", (tip_height,)
    )
    report["new_tip"] = {
        "height": tip_height,
        "hash": new_tip,
        "indexed": after.as_dict(),
        "hash_changed": new_tip != old_tip,
        "old_coinbase_present": db.scalar(
            "SELECT COUNT(*) FROM transactions WHERE chain = 'bitcoin' AND txid = ?", (old_tx,)
        ),
        "new_coinbase": None if not new_tx else new_tx[0]["txid"],
        "reorgs": indexer.reorgs(),
    }
    # Leave the node as we found it: reconsider the abandoned block so the next
    # run starts from a single chain again.
    adapter.client.call("reconsiderblock", old_tip)
    db.close()
    return report


def main() -> int:
    out: dict = {}
    ok = True
    try:
        out["evm"] = evm_reorg()
        fork = out["evm"]["fork_b"]
        ok = ok and fork["hash_changed"] and fork["old_tx_present"] == 0 and fork["new_tx_present"] == 1
    except Exception as exc:  # noqa: BLE001 - report, do not hide
        out["evm"] = {
            "chain": "ethereum",
            "error": f"{type(exc).__name__}: {exc}",
            "where": traceback.format_exc(limit=4).strip().splitlines()[-3:],
        }
        ok = False
    try:
        out["bitcoin"] = bitcoin_reorg()
        tip = out["bitcoin"]["new_tip"]
        ok = ok and tip["hash_changed"] and tip["old_coinbase_present"] == 0
    except Exception as exc:  # noqa: BLE001
        out["bitcoin"] = {
            "chain": "bitcoin",
            "error": f"{type(exc).__name__}: {exc}",
            "where": traceback.format_exc(limit=4).strip().splitlines()[-3:],
        }
        ok = False
    out["both_corrected"] = ok
    print(json.dumps(out, indent=2, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
