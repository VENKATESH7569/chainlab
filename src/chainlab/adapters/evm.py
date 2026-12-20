"""Ethereum and every EVM-compatible chain, including BNB Smart Chain.

The adapter speaks plain JSON-RPC to a node you run: eth_blockNumber,
eth_getBlockByNumber, eth_getTransactionByHash, eth_getBalance, eth_call,
eth_getLogs, eth_sendRawTransaction. Nothing here knows what an explorer is.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from chainlab.adapters.base import BlockBundle, ChainAdapter, NormalizedLog, NormalizedTransaction
from chainlab.chains import ChainSpec
from chainlab.config import ChainConfig
from chainlab.crypto import secp256k1
from chainlab.crypto.keccak import keccak_256
from chainlab.endpoints import FallbackClient, client_for
from chainlab.errors import CapabilityError, RpcError, ValidationError
from chainlab.models import Balance, Block, HistoryEntry, ReadOnlyResult, Transaction
from chainlab.rpc import JsonRpcClient
from chainlab.tokens import (
    ERC165_ID,
    ERC721,
    ERC721_ID,
    ERC1155_ID,
    TokenInfo,
    TokenTransfer,
    classify_log,
    standard_from_interface_ids,
)
from chainlab.units import format_units

RECEIPT_BATCH = 40


def _int(value: Any, default: int | None = None) -> int | None:
    if value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 16) if value.startswith("0x") else int(value)
    raise ValidationError(f"cannot read an integer from {value!r}")


def _checksum(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return secp256k1.to_checksum_address(value)
    except ValidationError:
        return value


class EvmAdapter(ChainAdapter):
    kind = "evm"

    def __init__(self, spec: ChainSpec, client: JsonRpcClient | FallbackClient) -> None:
        super().__init__(spec, client)

    @classmethod
    def from_config(cls, spec: ChainSpec, config: ChainConfig) -> EvmAdapter:
        # Every configured endpoint, tried in order: the first that answers is
        # the one the adapter (and so the caller) reports as the source.
        client = client_for(config, chain=spec.key)
        return cls(spec, client)

    # -- metadata ---------------------------------------------------------
    def capabilities(self) -> dict[str, str]:
        return {
            "blocks": "node (eth_getBlockByNumber)",
            "transactions": "node (eth_getTransactionByHash)",
            "balance": "node (eth_getBalance)",
            "history": "indexer only: an EVM node keeps no address index",
            "contracts": "read-only calls and logs (eth_call, eth_getLogs)",
            "broadcast": "node (eth_sendRawTransaction)",
            "signing": "local, secp256k1 + EIP-155 / EIP-1559",
        }

    def chain_id(self) -> int:
        return int(_int(self.client.call("eth_chainId")) or 0)

    def status(self) -> dict[str, Any]:
        height = self.get_block_height()
        chain_id = self.chain_id()
        return {
            "chain": self.chain,
            "height": height,
            "endpoint": self.endpoint,
            "network": self.network,
            "chain_id": chain_id,
            "expected_chain_id": self.spec.chain_id,
            "chain_id_matches": (None if self.spec.chain_id is None else chain_id == self.spec.chain_id),
        }

    # -- reads ------------------------------------------------------------
    def get_block_height(self) -> int:
        return int(_int(self.client.call("eth_blockNumber")) or 0)

    def _block_payload(self, identifier: int | str, *, full: bool) -> dict[str, Any]:
        if isinstance(identifier, int):
            payload = self.client.call("eth_getBlockByNumber", hex(identifier), full)
        elif identifier in {"latest", "pending", "safe", "finalized", "earliest"}:
            payload = self.client.call("eth_getBlockByNumber", identifier, full)
        else:
            payload = self.client.call("eth_getBlockByHash", identifier, full)
        if payload is None:
            raise ValidationError(f"block {identifier!r} not found on {self.chain}")
        return payload

    def get_block(self, identifier: int | str) -> Block:
        payload = self._block_payload(identifier, full=False)
        transactions = payload.get("transactions") or []
        return Block(
            chain=self.chain,
            height=int(_int(payload["number"]) or 0),
            hash=payload["hash"],
            parent_hash=payload.get("parentHash"),
            timestamp=_int(payload.get("timestamp")),
            tx_count=len(transactions),
            txids=tuple(transactions),
        )

    def get_transaction(self, txid: str) -> Transaction:
        payload = self.client.call("eth_getTransactionByHash", txid)
        if payload is None:
            raise ValidationError(f"transaction {txid} not found on {self.chain}")
        receipt = self.client.call("eth_getTransactionReceipt", txid)
        status = "pending"
        fee = None
        if receipt:
            # Receipts from before Byzantium carry no status field; such a
            # transaction is in a block, so it is confirmed, as block_bundle says.
            status = "failed" if _int(receipt.get("status")) == 0 else "confirmed"
            gas_used = _int(receipt.get("gasUsed")) or 0
            price = _int(receipt.get("effectiveGasPrice")) or _int(payload.get("gasPrice")) or 0
            fee = gas_used * price
        return Transaction(
            chain=self.chain,
            txid=txid,
            block_height=_int(payload.get("blockNumber")),
            block_time=None,
            from_address=_checksum(payload.get("from")),
            to_address=_checksum(payload.get("to")),
            value=_int(payload.get("value"), 0) or 0,
            fee=fee,
            status=status,
            raw=payload,
        )

    def get_balance(self, address: str) -> Balance:
        checked = secp256k1.validate_address(address)
        amount = int(_int(self.client.call("eth_getBalance", checked, "latest")) or 0)
        return Balance(
            chain=self.chain,
            address=checked,
            amount=amount,
            height=self.get_block_height(),
            note=f"{format_units(amount, self.spec.decimals)} {self.spec.symbol}",
        )

    def get_history(self, address: str, limit: int = 25) -> list[HistoryEntry]:
        raise CapabilityError(
            "an EVM node keeps no address index, so history comes from the local indexer: "
            f"run `chainlab index run --chain {self.chain}` and then "
            f"`chainlab analysis address --chain {self.chain} --address {address}`"
        )

    def get_block_hash(self, height: int) -> str:
        payload = self.client.call("eth_getBlockByNumber", hex(height), False)
        if payload is None:
            raise ValidationError(f"block {height} not found on {self.chain}")
        return str(payload["hash"])

    def finalized_height(self) -> int | None:
        """Ask the node for its `finalized` block; fall back to the depth."""
        try:
            payload = self.client.call("eth_getBlockByNumber", "finalized", False)
        except RpcError:
            return super().finalized_height()
        if not payload:
            return super().finalized_height()
        return int(_int(payload["number"]) or 0)

    def get_code(self, address: str) -> str:
        return self.client.call("eth_getCode", secp256k1.validate_address(address), "latest")

    def get_nonce(self, address: str) -> int:
        return int(_int(self.client.call("eth_getTransactionCount", address, "pending")) or 0)

    def gas_price(self) -> int:
        return int(_int(self.client.call("eth_gasPrice")) or 0)

    def estimate_gas(self, call: dict[str, Any]) -> int:
        return int(_int(self.client.call("eth_estimateGas", call)) or 0)

    def call_readonly(
        self,
        target: str,
        data: str = "",
        *,
        sender: str | None = None,
        block: str = "latest",
        **kwargs: Any,
    ) -> ReadOnlyResult:
        call: dict[str, Any] = {"to": secp256k1.validate_address(target), "data": data or "0x"}
        if sender:
            call["from"] = secp256k1.validate_address(sender)
        output = self.client.call("eth_call", call, block)
        return ReadOnlyResult(
            chain=self.chain,
            target=target,
            method="eth_call",
            output=str(output),
            note="read-only call against your own node; no state was changed",
        )

    def get_logs(
        self,
        *,
        address: str | None = None,
        from_height: int = 0,
        to_height: int | str = "latest",
        topics: Sequence[str] = (),
    ) -> list[NormalizedLog]:
        filt: dict[str, Any] = {
            "fromBlock": hex(from_height) if isinstance(from_height, int) else from_height,
            "toBlock": hex(to_height) if isinstance(to_height, int) else to_height,
        }
        if address:
            filt["address"] = secp256k1.validate_address(address)
        if topics:
            filt["topics"] = list(topics)
        raw = self.client.call("eth_getLogs", filt) or []
        return [
            NormalizedLog(
                txid=item["transactionHash"],
                log_index=int(_int(item["logIndex"]) or 0),
                address=_checksum(item["address"]) or item["address"],
                topics=tuple(item.get("topics") or ()),
                data=item.get("data", "0x"),
            )
            for item in raw
        ]

    # -- writes -----------------------------------------------------------
    def broadcast_transaction(self, raw: bytes | str) -> str:
        payload = raw.hex() if isinstance(raw, bytes) else raw
        if not payload.startswith("0x"):
            payload = "0x" + payload
        return str(self.client.call("eth_sendRawTransaction", payload))

    # -- indexer ----------------------------------------------------------
    def block_bundle(self, height: int) -> BlockBundle:
        payload = self._block_payload(height, full=True)
        block = Block(
            chain=self.chain,
            height=int(_int(payload["number"]) or 0),
            hash=payload["hash"],
            parent_hash=payload.get("parentHash"),
            timestamp=_int(payload.get("timestamp")),
            tx_count=len(payload.get("transactions") or []),
        )
        raw_transactions = payload.get("transactions") or []
        txids = [item["hash"] for item in raw_transactions]
        receipts: dict[str, dict[str, Any]] = {}
        for start in range(0, len(txids), RECEIPT_BATCH):
            chunk = txids[start : start + RECEIPT_BATCH]
            calls = [("eth_getTransactionReceipt", [txid]) for txid in chunk]
            for txid, receipt in zip(chunk, self.client.batch(calls), strict=True):
                if receipt:
                    receipts[txid] = receipt
        transactions: list[NormalizedTransaction] = []
        logs: list[NormalizedLog] = []
        for item in raw_transactions:
            txid = item["hash"]
            receipt = receipts.get(txid) or {}
            gas_used = _int(receipt.get("gasUsed")) or 0
            price = _int(receipt.get("effectiveGasPrice")) or _int(item.get("gasPrice")) or 0
            status = "confirmed"
            if receipt and _int(receipt.get("status")) == 0:
                status = "failed"
            transactions.append(
                NormalizedTransaction(
                    txid=txid,
                    from_address=_checksum(item.get("from")),
                    to_address=_checksum(item.get("to")),
                    value=_int(item.get("value"), 0) or 0,
                    fee=gas_used * price if receipt else None,
                    status=status,
                    block_height=block.height,
                    block_time=block.timestamp,
                    extra={"type": item.get("type", "0x0"), "input": item.get("input", "0x")},
                )
            )
            for log in receipt.get("logs") or []:
                logs.append(
                    NormalizedLog(
                        txid=txid,
                        log_index=int(_int(log["logIndex"]) or 0),
                        address=_checksum(log["address"]) or log["address"],
                        topics=tuple(log.get("topics") or ()),
                        data=log.get("data", "0x"),
                    )
                )
        transfers: list[TokenTransfer] = []
        for log in logs:
            transfers.extend(
                classify_log(
                    txid=log.txid,
                    log_index=log.log_index,
                    address=log.address,
                    topics=log.topics,
                    data=log.data,
                )
            )
        return BlockBundle(
            block=block,
            transactions=tuple(transactions),
            logs=tuple(logs),
            token_transfers=tuple(transfers),
        )

    # -- tokens -----------------------------------------------------------
    def _static_call(self, address: str, signature: str, words: Sequence[int] = ()) -> str | None:
        """A read-only call that returns raw hex, or None when the contract
        does not implement it. Reverting is the normal answer here: a token
        that has no symbol() is not an error, it is a token without a symbol."""
        data = "0x" + keccak_256(signature.encode("ascii")).hex()[:8]
        for word in words:
            data += word.to_bytes(32, "big").hex()
        try:
            return str(self.client.call("eth_call", {"to": address, "data": data}, "latest"))
        except RpcError:
            return None

    def _uint_call(self, address: str, signature: str, words: Sequence[int] = ()) -> int | None:
        output = self._static_call(address, signature, words)
        if not output or output == "0x" or len(output) < 66:
            return None
        return int(output[2:66], 16)

    def _string_call(self, address: str, signature: str) -> str | None:
        output = self._static_call(address, signature)
        if not output or len(output) < 130:
            return None
        raw = bytes.fromhex(output[2:])
        offset = int.from_bytes(raw[0:32], "big")
        if offset + 32 > len(raw):
            return None
        length = int.from_bytes(raw[offset : offset + 32], "big")
        text = raw[offset + 32 : offset + 32 + length]
        try:
            return text.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def token_metadata(self, address: str) -> TokenInfo | None:
        """Ask the contract what it is: ERC-165 for the standard, then its own
        metadata. Nothing here guesses a standard from an event shape."""
        target = secp256k1.validate_address(address)
        supported = {
            interface: self._uint_call(target, "supportsInterface(bytes4)", [int(interface, 16) << 224])
            == 1
            for interface in (ERC165_ID, ERC721_ID, ERC1155_ID)
        }
        decimals = self._uint_call(target, "decimals()")
        symbol = self._string_call(target, "symbol()")
        name = self._string_call(target, "name()")
        supply = self._uint_call(target, "totalSupply()")
        standard = standard_from_interface_ids(supported, decimals=decimals)
        if standard == "unknown" and symbol is None and name is None and decimals is None:
            return None
        extra: dict[str, Any] = {"erc165": {key: value for key, value in supported.items() if value}}
        if standard == ERC721 and supply is None:
            extra["note"] = "ERC-721 without totalSupply(); the index counts mint events instead"
        return TokenInfo(
            address=target,
            standard=standard,
            symbol=symbol,
            name=name,
            decimals=decimals,
            total_supply=None if supply is None else str(supply),
            source="node (eth_call)",
            extra=extra,
        )

    def token_uri(self, address: str, token_id: int) -> str | None:
        """baseURI + id for an ERC-721, or None when the contract has no metadata."""
        output = self._static_call(secp256k1.validate_address(address), "tokenURI(uint256)", [token_id])
        if not output or len(output) < 130:
            return None
        raw = bytes.fromhex(output[2:])
        offset = int.from_bytes(raw[0:32], "big")
        if offset + 32 > len(raw):
            return None
        length = int.from_bytes(raw[offset : offset + 32], "big")
        try:
            return raw[offset + 32 : offset + 32 + length].decode("utf-8")
        except UnicodeDecodeError:
            return None
