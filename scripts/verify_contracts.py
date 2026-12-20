"""Verify deployed contracts against the artifacts, without an explorer.

There is no block explorer in this project, by design, so "verified" here means
something narrower and checkable:

1. the address holds code;
2. that code is the artifact's runtime bytecode, with the immutable values the
   constructor wrote masked out (the compiler tells us where they are);
3. the constructor's work is visible in the contract's own getters.

It does **not** prove the Solidity source matches, the way an explorer's source
verification does: the artifact is the reference, and whoever built it could
have built something else. Say it that way and nobody is misled.

    python scripts/verify_contracts.py --deployments /tmp/chainlab-deployments.json
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab.adapters.evm import EvmAdapter
from chainlab.chains import get_chain_spec
from chainlab.config import ChainConfig
from chainlab.contracts import evm as toolkit
from chainlab.crypto.keccak import keccak_256

# What each contract should say about itself, read from its own getters.
GETTERS: dict[str, tuple[tuple[str, str], ...]] = {
    "ChainlabToken": (
        ("name()", "string"),
        ("symbol()", "string"),
        ("decimals()", "uint8"),
        ("cap()", "uint256"),
        ("owner()", "address"),
    ),
    "ChainlabNFT": (
        ("name()", "string"),
        ("symbol()", "string"),
        ("maxSupply()", "uint256"),
        ("royaltyBps()", "uint256"),
        ("baseURI()", "string"),
        ("creator()", "address"),
    ),
    "ChainlabMultiToken": (
        ("maxSupplyPerId()", "uint256"),
        ("uri()", "string"),
        ("owner()", "address"),
    ),
    "FixedPriceSale": (
        ("price()", "uint256"),
        ("seller()", "address"),
        ("nft()", "address"),
    ),
    "SimpleMarketplace": (
        ("feeBps()", "uint256"),
        ("feeRecipient()", "address"),
        ("owner()", "address"),
        ("MAX_FEE_BPS()", "uint256"),
    ),
}


def mask(code: str, references: dict) -> str:
    """Zero the bytes the compiler says hold immutable values."""
    raw = bytearray.fromhex(code[2:] if code.startswith("0x") else code)
    for entries in references.values():
        for entry in entries:
            start = int(entry["start"])
            length = int(entry["length"])
            raw[start : start + length] = b"\x00" * length
    return raw.hex()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deployments",
        default=os.environ.get("CHAINLAB_DEPLOYMENTS", "/tmp/chainlab-deployments.json"),
        help="JSON written by scripts/devnet_lifecycle.py",
    )
    parser.add_argument("--endpoint", default=os.environ.get("CHAINLAB_ETHEREUM_ENDPOINT"))
    args = parser.parse_args()

    deployments = json.loads(pathlib.Path(args.deployments).read_text(encoding="utf-8"))
    endpoint = args.endpoint or deployments.get("endpoint") or "http://127.0.0.1:8545"
    adapter = EvmAdapter.from_config(
        get_chain_spec("ethereum"), ChainConfig(key="ethereum", endpoint=endpoint)
    )

    results = []
    ok = True
    for name, address in deployments["contracts"].items():
        artifact_path = ROOT / "contracts" / "artifacts" / f"{name}.json"
        payload = json.loads(artifact_path.read_text(encoding="utf-8"))
        on_chain = adapter.get_code(address)
        expected_hex = payload["deployedBytecode"]
        expected = expected_hex if expected_hex.startswith("0x") else "0x" + expected_hex
        references = payload.get("immutableReferences") or {}
        code_matches = bool(on_chain) and mask(on_chain, references) == mask(expected, references)
        entry = {
            "contract": name,
            "address": address,
            "code_bytes": (len(on_chain) - 2) // 2,
            "code_matches_artifact": code_matches,
            "immutable_slots_masked": sum(len(items) for items in references.values()),
            "state": {},
        }
        for signature, returns in GETTERS.get(name, ()):
            try:
                value = toolkit.call(adapter, address, signature, [], [], returns=returns)
            except Exception as error:  # noqa: BLE001 - report, do not hide
                value = f"unreadable: {type(error).__name__}"
            entry["state"][signature] = value
        if name in {"ChainlabNFT", "ChainlabMultiToken"}:
            interface = "0x80ac58cd" if name == "ChainlabNFT" else "0xd9b67a26"
            entry["supports_interface"] = toolkit.call(
                adapter, address, "supportsInterface(bytes4)", ["bytes4"], [interface], returns="bool"
            )
        entry["ok"] = code_matches and not any(
            isinstance(value, str) and value.startswith("unreadable")
            for value in entry["state"].values()
        )
        ok = ok and entry["ok"]
        results.append(entry)

    print(
        json.dumps(
            {
                "endpoint": endpoint,
                "verified": ok,
                "contracts": results,
                "note": (
                    "code is compared to the artifact with immutable slots masked; this proves "
                    "the deployed code is that artifact's runtime code, not that the source "
                    "matches, which would need an explorer or a reproducible build"
                ),
                "code_hashes": {
                    item["contract"]: "0x" + keccak_256(bytes.fromhex(adapter.get_code(item["address"])[2:])).hex()
                    for item in results
                },
            },
            indent=2,
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
