"""Record real node responses into tests/fixtures for the offline test suite.

The suite must never touch a network, so the adapter tests replay responses
captured from a live devnet and a live regtest node. This script is how those
files were produced; run it again if the RPC shapes change.

    anvil --port 8545 &
    bitcoind -regtest -datadir=/tmp/btcreg -rpcuser=dev -rpcpassword=dev \
        -rpcport=18443 -txindex=1 -fallbackfee=0.0002 -daemon
    python scripts/record_fixtures.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab.adapters.bitcoin import BitcoinAdapter
from chainlab.adapters.evm import EvmAdapter
from chainlab.chains import get_chain_spec
from chainlab.config import ChainConfig
from chainlab.contracts import evm as contracts

FIXTURES = ROOT / "tests" / "fixtures"
ANVIL_KEY = int("ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80", 16)


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def record(self, method: str, params: list[object], result: object) -> None:
        self.calls.append({"method": method, "params": params, "result": result})

    def dump(self, path: pathlib.Path, note: str) -> None:
        payload = {"note": note, "calls": self.calls}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=1, sort_keys=False) + "\n", encoding="utf-8")
        print(f"wrote {path} ({len(self.calls)} calls)")


def record_ethereum() -> None:
    adapter = EvmAdapter.from_config(
        get_chain_spec("ethereum"),
        ChainConfig(
            key="ethereum",
            endpoint=os.environ.get("CHAINLAB_ETHEREUM_ENDPOINT", "http://127.0.0.1:8545"),
        ),
    )
    artifact = contracts.ContractArtifact.load(ROOT / "examples/contracts/out/Counter.sol/Counter.json")
    deployed = contracts.deploy(adapter, ANVIL_KEY, artifact, args=[5])
    address = deployed["contract_address"]
    contracts.send(adapter, ANVIL_KEY, address, "increment()")

    recorder = Recorder()
    client = adapter.client

    def capture(method: str, *params: object) -> object:
        result = client.call(method, *params)
        recorder.record(method, list(params), result)
        return result

    capture("eth_chainId")
    capture("eth_blockNumber")
    capture("eth_getBalance", "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266", "latest")
    capture("eth_getCode", address, "latest")
    capture("eth_getTransactionCount", "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266", "pending")
    capture("eth_gasPrice")
    height = int(capture("eth_blockNumber"), 16)  # type: ignore[arg-type]
    for probe in range(max(0, height - 3), height + 1):
        capture("eth_getBlockByNumber", hex(probe), False)
        block = capture("eth_getBlockByNumber", hex(probe), True)
        for item in block.get("transactions", []):  # type: ignore[union-attr]
            capture("eth_getTransactionByHash", item["hash"])
            capture("eth_getTransactionReceipt", item["hash"])
    capture("eth_call", {"to": address, "data": contracts.encode_call("count()")}, "latest")
    capture("eth_call", {"to": address, "data": contracts.encode_call("owner()")}, "latest")
    capture("eth_getLogs", {"address": address, "fromBlock": "0x0", "toBlock": "latest"})
    recorder.dump(
        FIXTURES / "ethereum" / "devnet.json",
        f"Recorded from a local anvil devnet (chain 31337) after deploying Counter at {address} and calling increment().",
    )
    (FIXTURES / "ethereum" / "address.txt").write_text(address + "\n", encoding="utf-8")


def record_bitcoin() -> None:
    adapter = BitcoinAdapter.from_config(
        get_chain_spec("bitcoin"),
        ChainConfig(
            key="bitcoin",
            endpoint=os.environ.get("CHAINLAB_BITCOIN_ENDPOINT", "http://127.0.0.1:18443"),
            username=os.environ.get("CHAINLAB_BITCOIN_USERNAME", "dev"),
            password=os.environ.get("CHAINLAB_BITCOIN_PASSWORD", "dev"),
        ),
    )
    client = adapter.client
    recorder = Recorder()

    def capture(method: str, *params: object) -> object:
        result = client.call(method, *params)
        recorder.record(method, list(params), result)
        return result

    info = capture("getblockchaininfo")
    height = int(info["blocks"])  # type: ignore[index]
    capture("getblockcount")
    for probe in range(max(0, height - 2), height + 1):
        block_hash = capture("getblockhash", probe)
        capture("getblock", block_hash, 1)
        block = capture("getblock", block_hash, 2)
        capture("getblockheader", block_hash)
        for item in block.get("tx", [])[:2]:  # type: ignore[union-attr]
            capture("getrawtransaction", item["txid"], True)
    address = adapter.client.call("getnewaddress", "fixtures")
    adapter.client.call("sendtoaddress", address, 0.05)
    adapter.client.call("generatetoaddress", 1, address)
    capture("scantxoutset", "start", [f"addr({address})"])
    capture("getmempoolinfo")
    recorder.dump(
        FIXTURES / "bitcoin" / "regtest.json",
        "Recorded from a local bitcoind regtest node with txindex=1, after mining and funding a fresh address.",
    )


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in {"both", "ethereum"}:
        record_ethereum()
    if which in {"both", "bitcoin"}:
        record_bitcoin()
