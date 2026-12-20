"""The whole token and marketplace lifecycle, against a real anvil devnet.

Deploy the five example contracts, then drive them: mint, transfer, approve,
list, buy, cancel, royalties, and the failure paths (insufficient funds, wrong
owner, sold out). Every check is an assertion on what the node returned, and
the indexer is run at the end so the same run proves the tokens land in the
local index with the right standard and history.

    anvil --port 8545 --chain-id 31337 &
    python scripts/devnet_lifecycle.py

The keys below are anvil's own published development keys. They are public
knowledge, they exist so a devnet has funded accounts, and they must never hold
anything on a real network. Nothing in this project is meant to run on a mainnet.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import sys
import tempfile
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab.adapters.evm import EvmAdapter
from chainlab.chains import get_chain_spec
from chainlab.config import ChainConfig
from chainlab.contracts import evm as toolkit
from chainlab.crypto import secp256k1
from chainlab.errors import RpcError
from chainlab.indexer import analysis
from chainlab.indexer.db import Database
from chainlab.indexer.indexer import Indexer
from chainlab.tokens import ERC20, ERC721, ERC1155
from chainlab.tx.evm_tx import DynamicFeeTransaction, address_to_bytes

ETHER = 10**18

# anvil's default accounts, in order. Public development keys.
DEV_KEYS = [
    int("ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80", 16),
    int("59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d", 16),
    int("5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a", 16),
    int("7c852118294e51e653712a81e05800f419141751be58f605c371e15141b007a6", 16),
    int("47e179ec197488593b187f80a00eb0da91f1b9d0b13f8733639f19c30a34926a", 16),
    int("8b3a350cf5c34c9194ca85829a2df0ec3153be0318b5e2d3348e872092edffba", 16),
]

CREATOR, SELLER, BUYER, OTHER, HOLDER, FEE_RECIPIENT = range(6)


def address_of(key: int) -> str:
    return secp256k1.to_checksum_address(
        secp256k1.public_key_to_address(secp256k1.private_key_to_public(key))
    )


class Run:
    """Collects the steps so the output is a record, not a wall of prints."""

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    def check(self, name: str, condition: bool, detail: Any = None) -> None:
        entry = {"step": name, "ok": bool(condition)}
        if detail is not None:
            entry["detail"] = detail
        self.steps.append(entry)
        if not condition:
            raise AssertionError(f"{name} failed: {detail}")

    def record(self, name: str, detail: Any) -> None:
        self.steps.append({"step": name, "ok": True, "detail": detail})


def revert_reason(error: RpcError) -> str:
    """Pull the string out of Error(string) revert data."""
    data = error.data
    if isinstance(data, dict):
        data = data.get("data") or data.get("message")
    if not isinstance(data, str) or not data.startswith("0x") or len(data) < 10:
        return str(error.message)
    raw = bytes.fromhex(data[2:])
    if raw[:4] != bytes.fromhex("08c379a0"):
        return f"custom error 0x{raw[:4].hex()}"
    offset = int.from_bytes(raw[4:36], "big")
    length = int.from_bytes(raw[36 + offset - 32 : 36 + offset], "big")
    return raw[36 + offset : 36 + offset + length].decode("utf-8", "replace")


def main() -> int:
    endpoint = os.environ.get("CHAINLAB_ETHEREUM_ENDPOINT", "http://127.0.0.1:8545")
    adapter = EvmAdapter.from_config(
        get_chain_spec("ethereum"), ChainConfig(key="ethereum", endpoint=endpoint)
    )
    accounts = [address_of(key) for key in DEV_KEYS]
    creator, seller, buyer, other, holder, fee_recipient = accounts
    run = Run()

    def call(address: str, signature: str, types: list[str], values: list[Any], returns: str) -> Any:
        return toolkit.call(adapter, address, signature, types, values, returns=returns)

    def send(account: int, address: str, signature: str, types: list[str], values: list[Any], value: int = 0):
        result = toolkit.send(adapter, DEV_KEYS[account], address, signature, types, values, value=value)
        if result.get("status") != "confirmed":
            raise AssertionError(f"{signature} did not confirm: {result}")
        return result

    def expect_revert(
        name: str,
        address: str,
        signature: str,
        types: list[str],
        values: list[Any],
        contains: str,
        *,
        sender: str | int,
        value: int = 0,
    ) -> None:
        data = toolkit.encode_call(signature, types, values)
        from_address = accounts[sender] if isinstance(sender, int) else sender
        payload: dict[str, Any] = {"to": address, "data": data, "from": from_address}
        if value:
            payload["value"] = hex(value)
        try:
            adapter.client.call("eth_call", payload, "latest")
        except RpcError as error:
            reason = revert_reason(error)
            run.check(f"revert: {name}", contains in reason, {"expected": contains, "reason": reason})
            return
        raise AssertionError(f"{name} was expected to revert with {contains!r} but succeeded")

    def balance(address: str) -> int:
        return adapter.get_balance(address).amount

    artifacts = {
        name: toolkit.ContractArtifact.load(ROOT / "contracts" / "artifacts" / f"{name}.json")
        for name in (
            "ChainlabToken",
            "ChainlabNFT",
            "ChainlabMultiToken",
            "FixedPriceSale",
            "SimpleMarketplace",
        )
    }

    # -- deploy -----------------------------------------------------------
    deployments: dict[str, str] = {}
    for name, args in (
        ("ChainlabToken", ("Chainlab Token", "CLB", 18, 10**24)),
        ("ChainlabNFT", ("Chainlab Collection", "CLB-NFT", 3, 500, "ipfs://chainlab/")),
        ("ChainlabMultiToken", ("ipfs://chainlab/items/{id}.json", 100)),
    ):
        result = toolkit.deploy(adapter, DEV_KEYS[CREATOR], artifacts[name], args)
        run.check(f"deploy {name}", result.get("status") == "confirmed", result.get("txid"))
        deployments[name] = result["contract_address"]
    token = deployments["ChainlabToken"]
    nft = deployments["ChainlabNFT"]
    multi = deployments["ChainlabMultiToken"]

    sale = toolkit.deploy(
        adapter, DEV_KEYS[SELLER], artifacts["FixedPriceSale"], (nft, 10**17)
    )["contract_address"]
    marketplace = toolkit.deploy(
        adapter, DEV_KEYS[CREATOR], artifacts["SimpleMarketplace"], (250, fee_recipient)
    )["contract_address"]
    deployments["FixedPriceSale"] = sale
    deployments["SimpleMarketplace"] = marketplace
    run.record("deployments", deployments)
    deployments_path = pathlib.Path(
        os.environ.get("CHAINLAB_DEPLOYMENTS", "/tmp/chainlab-deployments.json")
    )
    deployments_path.write_text(
        json.dumps(
            {
                "chain": "anvil devnet",
                "endpoint": endpoint,
                "chain_id": adapter.chain_id(),
                "contracts": deployments,
                "note": "addresses from one run of scripts/devnet_lifecycle.py on a local devnet",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # -- ERC-20 -----------------------------------------------------------
    send(CREATOR, token, "mint(address,uint256)", ["address", "uint256"], [creator, 1000 * ETHER])
    send(CREATOR, token, "transfer(address,uint256)", ["address", "uint256"], [seller, 100 * ETHER])
    send(SELLER, token, "approve(address,uint256)", ["address", "uint256"], [buyer, 40 * ETHER])
    send(BUYER, token, "transferFrom(address,address,uint256)", ["address", "address", "uint256"],
         [seller, buyer, 40 * ETHER])
    balances = {
        "creator": call(token, "balanceOf(address)", ["address"], [creator], "uint256"),
        "seller": call(token, "balanceOf(address)", ["address"], [seller], "uint256"),
        "buyer": call(token, "balanceOf(address)", ["address"], [buyer], "uint256"),
        "allowance_left": call(token, "allowance(address,address)", ["address", "address"],
                               [seller, buyer], "uint256"),
        "total_supply": call(token, "totalSupply()", [], [], "uint256"),
        "symbol": call(token, "symbol()", [], [], "string"),
        "decimals": call(token, "decimals()", [], [], "uint8"),
    }
    run.check("erc20 balances after mint, transfer and transferFrom", balances["creator"] == 900 * ETHER
              and balances["seller"] == 60 * ETHER and balances["buyer"] == 40 * ETHER, balances)
    run.check("erc20 allowance was spent", balances["allowance_left"] == 0, balances["allowance_left"])
    expect_revert("transfer more than the balance", token, "transfer(address,uint256)",
                  ["address", "uint256"], [other, 10**30], "balance too low", sender=seller)
    expect_revert("mint past the cap", token, "mint(address,uint256)", ["address", "uint256"],
                  [creator, 10**24], "cap exceeded", sender=creator)
    expect_revert("mint by a non-owner", token, "mint(address,uint256)", ["address", "uint256"],
                  [seller, 1], "not the owner", sender=seller)

    # -- ERC-721 with metadata and a royalty -------------------------------
    for _ in range(3):
        send(CREATOR, nft, "mint(address)", ["address"], [seller])
    uri = call(nft, "tokenURI(uint256)", ["uint256"], [1], "string")
    royalty, royalty_amount = call(
        nft, "royaltyInfo(uint256,uint256)", ["uint256", "uint256"], [1, ETHER], ["address", "uint256"]
    )
    run.check("erc721 metadata is baseURI + id", uri == "ipfs://chainlab/1", uri)
    run.check("erc721 royalty is 5% to the creator", royalty == creator and royalty_amount == ETHER // 20,
              {"receiver": royalty, "amount": royalty_amount})
    run.check("erc721 supports ERC-165 and ERC-721",
              call(nft, "supportsInterface(bytes4)", ["bytes4"], ["0x80ac58cd"], "bool") is True)
    run.check("erc721 does not claim ERC-1155",
              call(nft, "supportsInterface(bytes4)", ["bytes4"], ["0xd9b67a26"], "bool") is False)
    run.check("erc721 owner and balance", call(nft, "ownerOf(uint256)", ["uint256"], [1], "address") == seller
              and call(nft, "balanceOf(address)", ["address"], [seller], "uint256") == 3)
    run.check("tokenURI read through the adapter", adapter.token_uri(nft, 1) == "ipfs://chainlab/1",
              adapter.token_uri(nft, 1))
    expect_revert("mint past the supply cap", nft, "mint(address)", ["address"], [seller], "sold out",
                  sender=creator)
    expect_revert("transfer by someone who is not the owner", nft,
                  "transferFrom(address,address,uint256)", ["address", "address", "uint256"],
                  [creator, other, 1], "wrong owner", sender=creator)
    expect_revert("transfer by an unapproved spender", nft,
                  "transferFrom(address,address,uint256)", ["address", "address", "uint256"],
                  [seller, buyer, 1], "not allowed", sender=buyer)

    # -- ERC-1155 ---------------------------------------------------------
    send(CREATOR, multi, "mintBatch(address,uint256[],uint256[])", ["address", "uint256[]", "uint256[]"],
         [seller, [1, 2, 3], [10, 20, 30]])
    send(CREATOR, multi, "mint(address,uint256,uint256)", ["address", "uint256", "uint256"],
         [seller, 4, 100])
    send(SELLER, multi, "safeTransferFrom(address,address,uint256,uint256,bytes)",
         ["address", "address", "uint256", "uint256", "bytes"], [seller, buyer, 1, 5, b""])
    send(SELLER, multi, "safeBatchTransferFrom(address,address,uint256[],uint256[],bytes)",
         ["address", "address", "uint256[]", "uint256[]", "bytes"],
         [seller, buyer, [2, 3], [5, 15], b""])
    batch = call(multi, "balanceOfBatch(address[],uint256[])",
                 ["address[]", "uint256[]"], [[buyer, buyer, buyer], [1, 2, 3]], "uint256[]")
    run.check("erc1155 batch balances after single and batch transfers", batch == [5, 5, 15], batch)
    run.check("erc1155 balance of a token the buyer never held",
              call(multi, "balanceOf(address,uint256)", ["address", "uint256"], [buyer, 4], "uint256") == 0)
    expect_revert("erc1155 transfer more than the balance", multi,
                  "safeTransferFrom(address,address,uint256,uint256,bytes)",
                  ["address", "address", "uint256", "uint256", "bytes"], [buyer, other, 1, 6, b""],
                  "balance too low", sender=buyer)
    expect_revert("erc1155 mint past the per-id supply", multi, "mint(address,uint256,uint256)",
                  ["address", "uint256", "uint256"], [seller, 4, 1], "sold out", sender=creator)

    # -- fixed-price sale --------------------------------------------------
    send(SELLER, nft, "setApprovalForAll(address,bool)", ["address", "bool"], [sale, True])
    send(SELLER, sale, "list(uint256)", ["uint256"], [1])
    run.check("sale holds the token it listed",
              call(nft, "ownerOf(uint256)", ["uint256"], [1], "address") == sale)
    seller_before = balance(seller)
    send(BUYER, sale, "buy(uint256)", ["uint256"], [1], value=10**17)
    run.check("buyer owns the token after the fixed-price sale",
              call(nft, "ownerOf(uint256)", ["uint256"], [1], "address") == buyer)
    run.check("seller was paid the exact price", balance(seller) - seller_before == 10**17,
              {"delta": balance(seller) - seller_before})
    expect_revert("buying a token that already sold", sale, "buy(uint256)", ["uint256"], [1],
                  "not listed", sender=BUYER, value=10**17)
    expect_revert("listing a token you do not own", sale, "list(uint256)", ["uint256"], [2],
                  "not the seller", sender=BUYER)
    send(SELLER, sale, "list(uint256)", ["uint256"], [2])
    expect_revert("buying with too little", sale, "buy(uint256)", ["uint256"], [2], "wrong payment",
                  sender=BUYER, value=10**17 - 1)
    send(SELLER, sale, "cancel(uint256)", ["uint256"], [2])
    run.check("cancelled token came back to the seller",
              call(nft, "ownerOf(uint256)", ["uint256"], [2], "address") == seller)
    expect_revert("buying a cancelled listing", sale, "buy(uint256)", ["uint256"], [2], "not listed",
                  sender=BUYER, value=10**17)
    # A second sale contract the seller never approved: the listing is refused
    # rather than quietly taking a token the sale cannot move.
    sale2 = toolkit.deploy(
        adapter, DEV_KEYS[SELLER], artifacts["FixedPriceSale"], (nft, 2 * 10**17)
    )["contract_address"]
    expect_revert("listing without approving the sale", sale2, "list(uint256)", ["uint256"], [3],
                  "sale not approved", sender=SELLER)

    # -- marketplace: list, buy, royalty, fee ------------------------------
    send(SELLER, nft, "setApprovalForAll(address,bool)", ["address", "bool"], [marketplace, True])
    send(SELLER, marketplace, "list(address,uint256,uint256)", ["address", "uint256", "uint256"],
         [nft, 3, ETHER])
    expect_revert("listing someone else's token", marketplace, "list(address,uint256,uint256)",
                  ["address", "uint256", "uint256"], [nft, 1, ETHER], "wrong owner", sender=OTHER)
    expect_revert("listing at a price of zero", marketplace, "list(address,uint256,uint256)",
                  ["address", "uint256", "uint256"], [nft, 3, 0], "price is zero", sender=SELLER)
    expect_revert("buying an unlisted token", marketplace, "buy(address,uint256)",
                  ["address", "uint256"], [nft, 2], "not listed", sender=BUYER, value=ETHER)
    expect_revert("buying with too little", marketplace, "buy(address,uint256)", ["address", "uint256"],
                  [nft, 3], "wrong payment", sender=BUYER, value=ETHER - 1)
    expect_revert("cancelling someone else's listing", marketplace, "cancel(address,uint256)",
                  ["address", "uint256"], [nft, 3], "not the seller", sender=OTHER)

    creator_before, fee_before, seller_before = balance(creator), balance(fee_recipient), balance(seller)
    receipt = send(BUYER, marketplace, "buy(address,uint256)", ["address", "uint256"], [nft, 3], value=ETHER)
    creator_gain = balance(creator) - creator_before
    fee_gain = balance(fee_recipient) - fee_before
    seller_gain = balance(seller) - seller_before
    run.check("buyer owns the token after the marketplace sale",
              call(nft, "ownerOf(uint256)", ["uint256"], [3], "address") == buyer)
    run.check("royalty, fee and proceeds add up to the price",
              creator_gain == ETHER // 20 and fee_gain == ETHER * 250 // 10000
              and seller_gain == ETHER - creator_gain - fee_gain,
              {"creator": creator_gain, "fee": fee_gain, "seller": seller_gain})
    purchased_topic = toolkit.topic("Purchased(address,uint256,address,uint256,uint256,address,uint256)")
    events = [log for log in receipt["receipt"]["logs"] if log["topics"][0] == purchased_topic]
    run.check("the marketplace emitted one Purchased event", len(events) == 1, len(events))
    # Purchased indexes nft, tokenId and buyer, so the data is
    # (price, royalty, royaltyReceiver, fee).
    words = [int(events[0]["data"][2:][index * 64 : (index + 1) * 64], 16) for index in range(4)]
    run.check("the Purchased event carries the price, royalty and fee",
              words[0] == ETHER
              and words[1] == ETHER // 20
              and words[3] == ETHER * 250 // 10000
              and "0x" + f"{words[2]:040x}" == creator.lower(), words)
    run.check("the listing is gone after the sale",
              call(marketplace, "listings(address,uint256)", ["address", "uint256"], [nft, 3],
                   "address") == "0x" + "00" * 20)

    # A real reverted transaction: explicit gas, mined, status 0.
    with contextlib.suppress(RpcError):  # not every node exposes the anvil namespace
        adapter.client.call("anvil_setNextBlockBaseFeePerGas", 0)
    nonce = adapter.get_nonce(buyer)
    failed = DynamicFeeTransaction(
        chain_id=adapter.chain_id(),
        nonce=nonce,
        max_priority_fee_per_gas=0,
        max_fee_per_gas=10**9,
        gas=200000,
        to=address_to_bytes(marketplace),
        value=ETHER,
        data=bytes.fromhex(
            toolkit.encode_call("buy(address,uint256)", ["address", "uint256"], [nft, 3])[2:]
        ),
    ).sign(DEV_KEYS[BUYER])
    failed_txid = adapter.broadcast_transaction(failed)
    failed_receipt = toolkit.wait_for_receipt(adapter, failed_txid)
    run.check("a reverted buy is mined with status 0",
              int(failed_receipt["status"], 16) == 0, {"txid": failed_txid})

    # -- the index sees the same story -------------------------------------
    db_path = pathlib.Path(tempfile.mkdtemp()) / "lifecycle.sqlite3"
    db = Database(db_path)
    indexer = Indexer(db, adapter)
    report = indexer.index_range()
    registry = {row["address"].lower(): dict(row) for row in analysis.token_registry(db, "ethereum")}
    run.check("index: the ERC-20 is registered with its symbol and decimals",
              registry[token.lower()]["standard"] == ERC20
              and registry[token.lower()]["symbol"] == "CLB"
              and registry[token.lower()]["decimals"] == 18, registry.get(token.lower()))
    run.check("index: the collection is registered as ERC-721",
              registry[nft.lower()]["standard"] == ERC721, registry.get(nft.lower()))
    run.check("index: the multi-token is registered as ERC-1155",
              registry[multi.lower()]["standard"] == ERC1155, registry.get(multi.lower()))

    by_standard: dict[str, int] = {}
    for row in db.query("SELECT standard, COUNT(*) AS n FROM token_transfers GROUP BY standard"):
        by_standard[row["standard"]] = row["n"]
    run.check("index: transfer counts per standard",
              by_standard.get(ERC20) == 3 and by_standard.get(ERC721) == 8
              and by_standard.get(ERC1155) == 7, by_standard)

    owners = analysis.nft_owners(db, "ethereum", nft)
    owner_by_id = {row["token_id"]: row["owner"] for row in owners["tokens"]}
    # Token rows carry the address as it came out of the log topic: lower case.
    run.check("index: NFT ownership matches the chain",
              owner_by_id == {"1": buyer.lower(), "2": seller.lower(), "3": buyer.lower()},
              owner_by_id)

    fungible = {
        item["address"]: int(item["balance"])
        for item in analysis.token_balances(db, "ethereum", token)["holders"]
    }
    run.check("index: ERC-20 balances match the chain",
              fungible
              == {creator.lower(): 900 * ETHER, seller.lower(): 60 * ETHER, buyer.lower(): 40 * ETHER},
              fungible)

    multi_balances = {
        (item["address"], item["token_id"]): int(item["balance"])
        for item in analysis.token_balances(db, "ethereum", multi)["holders"]
    }
    run.check("index: ERC-1155 balances are per holder and per id",
              multi_balances.get((buyer.lower(), "1")) == 5
              and multi_balances.get((seller.lower(), "1")) == 5
              and multi_balances.get((buyer.lower(), "3")) == 15
              and multi_balances.get((seller.lower(), "4")) == 100,
              {f"{address}:{token_id}": balance for (address, token_id), balance in multi_balances.items()})

    batch_rows = db.query(
        "SELECT log_index, sub_index FROM token_transfers WHERE standard = ? AND token = ? "
        "ORDER BY height, log_index, sub_index",
        (ERC1155, multi.lower()),
    )
    run.check("index: the batch mint became one row per id",
              len(batch_rows) == 7 and any(row["sub_index"] == 2 for row in batch_rows),
              [dict(row) for row in batch_rows])

    history = analysis.token_transfers(db, "ethereum", token=nft, address=buyer)
    run.check("index: the buyer's NFT history is there", len(history) >= 2, len(history))

    print(
        json.dumps(
            {
                "chain": "anvil devnet",
                "endpoint": endpoint,
                "contracts": deployments,
                "index": report.as_dict(),
                "tokens_indexed": len(registry),
                "transfers_by_standard": by_standard,
                "steps": run.steps,
                "steps_ok": sum(1 for step in run.steps if step["ok"]),
                "note": (
                    "these are unaudited teaching contracts, run against a local devnet "
                    "with published development keys; nothing here is deployable to a mainnet"
                ),
            },
            indent=2,
        )
    )
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
