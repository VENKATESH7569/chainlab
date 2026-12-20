"""Cosmos SDK chains, through a node's own REST API.

A Cosmos node exposes gRPC, gRPC-web and a REST gateway; the REST gateway is
plain JSON over HTTP, which is the smallest thing to talk to from here. Every
call goes to a node you run: the same endpoint policy as everywhere else refuses
hosted providers and non-local addresses unless you say otherwise.

What this adapter does: height, blocks, balances, a transaction by hash, and a
read-only query against a module's REST path. What it does not do, and says so
when asked: signing and broadcasting (a Cosmos transaction is protobuf with a
signer, a fee and a sign mode, and a half-built encoder would be worse than
none), and an address index (a Cosmos node keeps none; the local indexer does).

Recorded shapes, not a live node: no gaiad ran on the machine this was built
on. The paths and field names come from the Cosmos SDK's REST gateway
documentation, and the tests replay those shapes. docs/cosmos-cardano.md says
this plainly.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from chainlab.adapters.base import BlockBundle, ChainAdapter, NormalizedTransaction
from chainlab.chains import ChainSpec
from chainlab.config import ChainConfig
from chainlab.endpoints import FallbackClient, http_client_for
from chainlab.errors import CapabilityError, ValidationError
from chainlab.models import Balance, Block, ReadOnlyResult, Transaction
from chainlab.rpc import HttpJsonClient
from chainlab.units import format_units

LATEST = "/cosmos/base/tendermint/v1beta1/blocks/latest"
BLOCK = "/cosmos/base/tendermint/v1beta1/blocks/{height}"
NODE_INFO = "/cosmos/base/tendermint/v1beta1/node_info"
BALANCES = "/cosmos/bank/v1beta1/balances/{address}"
TX = "/cosmos/tx/v1beta1/txs/{hash}"


def rest_client(
    config: ChainConfig,
) -> FallbackClient:
    """The node's REST gateway, with the endpoint policy applied.

    Several endpoints are tried in the configured order, exactly as a
    JSON-RPC chain's are.
    """
    return http_client_for(config, chain=config.key)


def _time_to_unix(text: str | None) -> int | None:
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def _hash_hex(value: Any) -> str:
    """A block hash as uppercase hex, from the gateway's base64 (or hex as-is)."""
    if not value:
        return ""
    text = str(value)
    if len(text) == 64 and all(c in "0123456789abcdefABCDEF" for c in text):
        return text.upper()
    try:
        return base64.b64decode(text, validate=True).hex().upper()
    except (ValueError, TypeError):
        return text


class CosmosAdapter(ChainAdapter):
    kind = "cosmos"

    def __init__(self, spec: ChainSpec, client: HttpJsonClient | FallbackClient) -> None:
        super().__init__(spec, client)

    @classmethod
    def from_config(cls, spec: ChainSpec, config: ChainConfig) -> CosmosAdapter:
        return cls(spec, rest_client(config))

    def capabilities(self) -> dict[str, str]:
        return {
            "blocks": "node REST (/cosmos/base/tendermint/v1beta1/blocks)",
            "transactions": "node REST (/cosmos/tx/v1beta1/txs)",
            "balance": "node REST (/cosmos/bank/v1beta1/balances)",
            "history": "indexer only: a Cosmos node keeps no address index",
            "broadcast": "not implemented: a Cosmos tx is protobuf with a signer, fee and sign mode",
            "signing": "not implemented",
            "tokens": "balances are per denom; the token index covers EVM and SPL only",
        }

    # -- reads ------------------------------------------------------------
    def _block_payload(self, path: str) -> dict[str, Any]:
        payload = self.client.get(path) or {}
        block = payload.get("block")
        if not isinstance(block, dict):
            raise ValidationError(f"{self.chain}: no block in the node's answer to {path}")
        return block

    def get_block_height(self) -> int:
        header = self._block_payload(LATEST).get("header") or {}
        height = header.get("height")
        if height is None:
            raise ValidationError(f"{self.chain}: the latest block has no height")
        return int(height)

    def status(self) -> dict[str, Any]:
        info = (self.client.get(NODE_INFO) or {}).get("default_node_info") or {}
        return {
            "chain": self.chain,
            "height": self.get_block_height(),
            "endpoint": self.endpoint,
            "network": info.get("network") or self.network,
            "moniker": info.get("moniker"),
            "node_version": (info.get("version") or ""),
        }

    def get_block(self, identifier: int | str) -> Block:
        if not isinstance(identifier, int):
            raise CapabilityError(
                "a Cosmos REST node addresses blocks by height, not by hash: pass a height"
            )
        path = BLOCK.format(height=identifier)
        payload = self.client.get(path) or {}
        block = payload.get("block")
        if not isinstance(block, dict):
            raise ValidationError(f"{self.chain}: no block in the node's answer to {path}")
        header = block.get("header") or {}
        # The block's own id is block_id.hash; header.app_hash is the hash of the
        # application state after the previous block, a different thing. The
        # parent is the header's last_block_id. The gateway sends both as base64.
        block_hash = _hash_hex((payload.get("block_id") or {}).get("hash"))
        parent_hash = _hash_hex((header.get("last_block_id") or {}).get("hash")) or None
        data = block.get("data") or {}
        txids: list[str] = []
        for raw in data.get("txs") or []:
            try:
                txids.append(hashlib.sha256(base64.b64decode(raw)).hexdigest().upper())
            except (ValueError, TypeError):
                continue
        return Block(
            chain=self.chain,
            height=int(header.get("height", identifier)),
            hash=block_hash,
            parent_hash=parent_hash,
            timestamp=_time_to_unix(header.get("time")),
            tx_count=len(txids),
            txids=tuple(txids),
        )

    def get_balance(self, address: str) -> Balance:
        """The balance in the chain's own denom, as an exact integer."""
        payload = self.client.get(BALANCES.format(address=address)) or {}
        balances = payload.get("balances") or []
        denom = self.spec.denom or (balances[0].get("denom") if balances else "")
        amount = 0
        found = False
        for entry in balances:
            if entry.get("denom") == denom:
                amount = int(entry.get("amount", 0))
                found = True
                break
        if not found and denom:
            amount = 0
        return Balance(
            chain=self.chain,
            address=address,
            amount=amount,
            height=None,
            note=(
                f"{format_units(amount, self.spec.decimals)} {self.spec.symbol}"
                f" ({denom or 'no denom declared'}); denoms other than the chain's own are ignored"
            ),
        )

    def get_transaction(self, txid: str) -> Transaction:
        payload = self.client.get(TX.format(hash=txid)) or {}
        response = payload.get("tx_response") or {}
        if not response:
            raise ValidationError(f"{self.chain}: no transaction {txid} on this node")
        # The REST answer carries the decoded transaction beside its response.
        tx = payload.get("tx") or {}
        messages = ((tx.get("body") or {}).get("messages") or [])
        sender = None
        for message in messages:
            sender = (
                message.get("from_address")
                or (message.get("sender"))
                or sender
            )
        return Transaction(
            chain=self.chain,
            txid=str(response.get("txhash") or txid),
            block_height=int(response["height"]) if response.get("height") else None,
            block_time=_time_to_unix(response.get("timestamp")),
            from_address=sender,
            to_address=None,
            value=0,
            fee=None,
            status="confirmed" if int(response.get("code", 0)) == 0 else "failed",
            raw={"messages": len(messages), "gas_used": response.get("gas_used")},
        )

    def get_history(self, address: str, limit: int = 25) -> list[Any]:
        raise CapabilityError(
            "a Cosmos node keeps no address index, so history comes from the local "
            f"indexer: run `chainlab index run --chain {self.chain}` and query the index"
        )

    def block_bundle(self, height: int) -> BlockBundle:
        """The block and its transaction hashes.

        A Cosmos transaction is protobuf inside a JSON envelope; this adapter
        does not decode messages, so the index records the hashes and the block,
        not the message contents. Saying that here keeps the index honest.
        """
        block = self.get_block(height)
        transactions = tuple(
            NormalizedTransaction(
                txid=txid,
                from_address=None,
                to_address=None,
                value=0,
                fee=None,
                status="confirmed",
                block_height=block.height,
                block_time=block.timestamp,
                extra={"decoded": False, "note": "Cosmos message decoding is not implemented"},
            )
            for txid in block.txids
        )
        return BlockBundle(block=block, transactions=transactions)

    def call_readonly(self, target: str, data: str = "", **kwargs: Any) -> ReadOnlyResult:
        """A module query: the target is a REST path, the data is ignored."""
        if not target.startswith("/"):
            raise CapabilityError(
                "a Cosmos read is a REST path such as "
                "/cosmos/bank/v1beta1/supply/by_denom?denom=uatom"
            )
        payload = self.client.get(target)
        return ReadOnlyResult(
            chain=self.chain,
            target=target,
            method="GET",
            output=json.dumps(payload, sort_keys=True),
            decoded=payload,
            note="read-only query against your own node; no state was changed",
        )

    def broadcast_transaction(self, raw: bytes | str) -> str:
        raise CapabilityError(
            "broadcasting a Cosmos transaction needs protobuf encoding of a TxBody, an AuthInfo "
            "with a fee and a sign mode, and a secp256k1 signature over the sign doc; this "
            "adapter does not implement that, and a half-built version would produce "
            "transactions a node rejects"
        )
