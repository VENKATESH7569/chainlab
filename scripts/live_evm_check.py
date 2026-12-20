"""End-to-end EVM check against a real local devnet (anvil or geth --dev).

Not part of the offline test suite: it needs a node. Run it with the node's
endpoint in CHAINLAB_ETHEREUM_ENDPOINT, or let it use the default
http://127.0.0.1:8545.

    anvil --port 8545 &
    python scripts/live_evm_check.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from chainlab.adapters.evm import EvmAdapter
from chainlab.chains import get_chain_spec
from chainlab.config import ChainConfig
from chainlab.contracts import evm as contracts

# anvil's first default account. Public knowledge, devnet only.
ANVIL_KEY = int("ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80", 16)
ANVIL_KEY_2 = int("59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d", 16)


def main() -> int:
    endpoint = os.environ.get("CHAINLAB_ETHEREUM_ENDPOINT", "http://127.0.0.1:8545")
    adapter = EvmAdapter.from_config(
        get_chain_spec("ethereum"), ChainConfig(key="ethereum", endpoint=endpoint)
    )
    report: dict[str, object] = {}
    report["status"] = adapter.status()
    height = adapter.get_block_height()
    report["height"] = height
    block = adapter.get_block(height)
    report["block"] = block.as_dict()
    sender = adapter.get_balance("0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266")
    report["balance"] = sender.as_dict()

    root = pathlib.Path(__file__).resolve().parents[1]
    artifact_path = root / "examples/contracts/out/Counter.sol/Counter.json"
    if not artifact_path.exists():
        # forge build has not run here; the fixture is the same compiled contract
        artifact_path = root / "tests/fixtures/ethereum/Counter.json"
    artifact = contracts.ContractArtifact.load(artifact_path)
    deployed = contracts.deploy(adapter, ANVIL_KEY, artifact, args=[7])
    report["deploy"] = {k: v for k, v in deployed.items() if k != "receipt"}
    address = deployed["contract_address"]
    report["count_before"] = contracts.call(adapter, address, "count()")
    report["owner"] = contracts.call(adapter, address, "owner()", returns="address")

    sent = contracts.send(adapter, ANVIL_KEY, address, "increment()")
    report["increment"] = {k: v for k, v in sent.items() if k != "receipt"}
    report["count_after"] = contracts.call(adapter, address, "count()")

    # A call that reverts: the node refuses the estimate, which is the honest
    # way to find out before sending. Force a gas limit to see a failed receipt.
    try:
        contracts.send(adapter, ANVIL_KEY_2, address, "setCount(uint256)", ["uint256"], [99])
        report["non_owner_estimate"] = "unexpectedly estimated"
    except Exception as exc:  # noqa: BLE001 - the point is to record what came back
        report["non_owner_estimate"] = f"{type(exc).__name__}: {exc}"
    forced = contracts._send_transaction(
        adapter,
        ANVIL_KEY_2,
        to=bytes.fromhex(address[2:]),
        data=bytes.fromhex(contracts.encode_call("setCount(uint256)", ["uint256"], [99])[2:]),
        gas=120000,
    )
    report["non_owner_tx"] = {k: v for k, v in forced.items() if k != "receipt"}

    report["events"] = contracts.events(adapter, address, "Incremented(address,uint256)")
    report["logs_from_indexer_path"] = [log.__dict__ for log in adapter.get_logs(address=address)]
    bundle = adapter.block_bundle(adapter.get_block_height())
    report["bundle"] = {
        "height": bundle.block.height,
        "transactions": len(bundle.transactions),
        "logs": len(bundle.logs),
        "first_tx": bundle.transactions[0].__dict__ if bundle.transactions else None,
    }
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
