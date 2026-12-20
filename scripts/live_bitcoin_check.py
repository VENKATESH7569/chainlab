"""End-to-end Bitcoin check against a real bitcoind regtest node.

    bitcoind -regtest -datadir=/tmp/btcreg -rpcuser=dev -rpcpassword=dev \\
        -rpcport=18443 -txindex=1 -fallbackfee=0.0002 -daemon
    python scripts/live_bitcoin_check.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from chainlab.adapters.bitcoin import BitcoinAdapter
from chainlab.chains import get_chain_spec
from chainlab.config import ChainConfig
from chainlab.crypto import keys as devkeys
from chainlab.tx import btc_tx


def main() -> int:
    endpoint = os.environ.get("CHAINLAB_BITCOIN_ENDPOINT", "http://127.0.0.1:18443")
    config = ChainConfig(
        key="bitcoin",
        endpoint=endpoint,
        username=os.environ.get("CHAINLAB_BITCOIN_USERNAME", "dev"),
        password=os.environ.get("CHAINLAB_BITCOIN_PASSWORD", "dev"),
    )
    adapter = BitcoinAdapter.from_config(get_chain_spec("bitcoin"), config)
    report: dict[str, object] = {}
    report["status"] = adapter.status()

    # A wallet to fund our own development keys.
    try:
        adapter.client.call("createwallet", "chainlab")
    except Exception as exc:  # noqa: BLE001 - the wallet may already exist
        report["createwallet"] = str(exc)
    miner_address = adapter.client.call("getnewaddress", "mining")
    adapter.client.call("generatetoaddress", 101, miner_address)
    report["height_after_mining"] = adapter.get_block_height()

    # Two development keys, imported so the node can fund them and see the spends.
    key_a = devkeys.from_secret("bitcoin", "11" * 32)
    key_b = devkeys.from_secret("bitcoin", "22" * 32)
    wif_a = devkeys.wif_encode(int.from_bytes(key_a.secret, "big"))
    wif_b = devkeys.wif_encode(int.from_bytes(key_b.secret, "big"))
    descriptors = []
    for wif in (wif_a, wif_b):
        info = adapter.client.call("getdescriptorinfo", f"wpkh({wif})")
        descriptors.append({"desc": info["descriptor"], "timestamp": "now"})
    report["import"] = adapter.client.call("importdescriptors", descriptors)
    adapter.client.call("sendtoaddress", key_a.address, 1.0)
    adapter.client.call("generatetoaddress", 1, miner_address)

    report["address_a"] = key_a.address
    report["address_b"] = key_b.address
    balance_a = adapter.get_balance(key_a.address)
    report["balance_a"] = balance_a.as_dict()
    report["utxos"] = adapter.get_utxos(key_a.address)

    utxos = [(item["txid"], item["vout"], item["value"]) for item in report["utxos"]]  # type: ignore[union-attr]
    tx = btc_tx.build_send(
        utxos,
        btc_tx.address_to_script_pubkey(key_b.address, "regtest"),
        amount=40_000_000,
        change_script=btc_tx.address_to_script_pubkey(key_a.address, "regtest"),
        fee=2_000,
    )
    tx = btc_tx.sign_p2wpkh(tx, 0, int.from_bytes(key_a.secret, "big"), utxos[0][2])
    raw = tx.serialize()
    txid = adapter.broadcast_transaction(raw)
    report["broadcast_txid"] = txid
    report["txid_matches"] = txid == tx.txid()
    adapter.client.call("generatetoaddress", 1, miner_address)

    report["balance_a_after"] = adapter.get_balance(key_a.address).as_dict()
    report["balance_b_after"] = adapter.get_balance(key_b.address).as_dict()
    report["transaction"] = adapter.get_transaction(txid).as_dict()
    report["script_read"] = adapter.call_readonly(key_b.address).as_dict()
    bundle = adapter.block_bundle(adapter.get_block_height())
    report["bundle"] = {
        "height": bundle.block.height,
        "tx_count": len(bundle.transactions),
        "first_tx": bundle.transactions[0].__dict__ if bundle.transactions else None,
    }
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
