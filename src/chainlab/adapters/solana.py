"""Solana, through a solana-test-validator or your own validator.

Solana has programs, not EVM contracts. Read-only program calls go through
simulateTransaction with signature verification off, which is how a program's
return data and logs are read without sending a transaction.

Balances are lamports. History comes from the node's own signature index
(getSignaturesForAddress), which is a node capability, not an explorer.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from typing import Any

from chainlab.adapters.base import BlockBundle, ChainAdapter, NormalizedTransaction
from chainlab.chains import ChainSpec
from chainlab.config import ChainConfig
from chainlab.errors import CapabilityError, RpcError, ValidationError
from chainlab.models import Balance, Block, HistoryEntry, ReadOnlyResult, Transaction
from chainlab.rpc import JsonRpcClient
from chainlab.tokens import (
    SPL_NFT,
    SPL_TOKEN,
    TokenInfo,
    TokenTransfer,
    spl_transfers_from_instructions,
)
from chainlab.tx import sol_tx
from chainlab.units import format_units

LAMPORTS = 10**9


class SolanaAdapter(ChainAdapter):
    kind = "solana"

    def __init__(self, spec: ChainSpec, client: JsonRpcClient) -> None:
        super().__init__(spec, client)

    @classmethod
    def from_config(cls, spec: ChainSpec, config: ChainConfig) -> SolanaAdapter:
        client = JsonRpcClient(
            config.endpoint,
            username=config.username,
            password=config.password,
            cookie_file=config.cookie_file,
            allow_nonlocal=config.allow_nonlocal,
        )
        return cls(spec, client)

    # -- metadata ---------------------------------------------------------
    def capabilities(self) -> dict[str, str]:
        return {
            "blocks": "node (getBlock)",
            "transactions": "node (getTransaction)",
            "balance": "node (getBalance)",
            "history": "node (getSignaturesForAddress, then getTransaction for direction)",
            "programs": "simulateTransaction for read-only calls; programs, not EVM contracts",
            "broadcast": "node (sendTransaction)",
            "signing": "local, ed25519",
        }

    def status(self) -> dict[str, Any]:
        slot = int(self.client.call("getSlot") or 0)
        height = int(self.client.call("getBlockHeight") or 0)
        version = self.client.call("getVersion") or {}
        return {
            "chain": self.chain,
            "height": height,
            "slot": slot,
            "endpoint": self.endpoint,
            "network": self.network,
            "version": version.get("solana-core"),
        }

    # -- reads ------------------------------------------------------------
    def get_block_height(self) -> int:
        return int(self.client.call("getBlockHeight") or 0)

    def get_slot(self) -> int:
        return int(self.client.call("getSlot") or 0)

    def get_block(self, identifier: int | str) -> Block:
        slot = int(identifier) if not isinstance(identifier, str) else int(identifier)
        payload = self.client.call(
            "getBlock",
            slot,
            {
                "encoding": "json",
                "transactionDetails": "signatures",
                "rewards": False,
                "maxSupportedTransactionVersion": 0,
            },
        )
        if payload is None:
            raise ValidationError(f"slot {slot} is not available on this node")
        signatures = payload.get("signatures") or []
        return Block(
            chain=self.chain,
            height=slot,
            hash=payload.get("blockhash", ""),
            parent_hash=payload.get("previousBlockhash"),
            timestamp=payload.get("blockTime"),
            tx_count=len(signatures),
            txids=tuple(signatures),
        )

    def get_transaction(self, signature: str) -> Transaction:
        payload = self.client.call(
            "getTransaction",
            signature,
            {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0},
        )
        if payload is None:
            raise ValidationError(f"transaction {signature} not found on {self.chain}")
        message = payload["transaction"]["message"]
        keys = [entry["pubkey"] if isinstance(entry, dict) else entry for entry in message["accountKeys"]]
        meta = payload.get("meta") or {}
        fee = int(meta.get("fee", 0))
        status = "failed" if meta.get("err") else "confirmed"
        pre = meta.get("preBalances") or []
        post = meta.get("postBalances") or []
        sender = keys[0] if keys else None
        return Transaction(
            chain=self.chain,
            txid=signature,
            block_height=payload.get("slot"),
            block_time=payload.get("blockTime"),
            from_address=sender,
            to_address=keys[1] if len(keys) > 1 else None,
            value=abs(post[0] - pre[0]) if pre and post else 0,
            fee=fee,
            status=status,
            raw=payload,
        )

    def get_balance(self, address: str) -> Balance:
        key = sol_tx.pubkey(address)
        result = self.client.call("getBalance", sol_tx.address_of(key))
        amount = int((result or {}).get("value", 0))
        return Balance(
            chain=self.chain,
            address=sol_tx.address_of(key),
            amount=amount,
            height=int((result or {}).get("context", {}).get("slot", 0)) or None,
            note=f"{format_units(amount, self.spec.decimals)} {self.spec.symbol}",
        )

    def get_history(self, address: str, limit: int = 10) -> list[HistoryEntry]:
        key = sol_tx.address_of(sol_tx.pubkey(address))
        signatures = self.client.call("getSignaturesForAddress", key, {"limit": max(1, min(limit, 25))}) or []
        entries: list[HistoryEntry] = []
        for item in signatures:
            signature = item["signature"]
            try:
                payload = self.client.call(
                    "getTransaction",
                    signature,
                    {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0},
                )
            except RpcError:
                payload = None
            direction = "seen"
            counterparty = None
            amount = 0
            fee = None
            if payload:
                meta = payload.get("meta") or {}
                keys = [
                    entry["pubkey"] if isinstance(entry, dict) else entry
                    for entry in payload["transaction"]["message"]["accountKeys"]
                ]
                if key in keys:
                    position = keys.index(key)
                    pre = meta.get("preBalances") or []
                    post = meta.get("postBalances") or []
                    if position < len(pre) and position < len(post):
                        delta = post[position] - pre[position]
                        direction = "in" if delta > 0 else ("out" if delta < 0 else "self")
                        amount = abs(delta)
                fee = int(meta.get("fee", 0)) if keys and keys[0] == key else None
                for instruction in payload["transaction"]["message"].get("instructions", []):
                    parsed = instruction.get("parsed") or {}
                    if isinstance(parsed, dict) and parsed.get("type") == "transfer":
                        info = parsed.get("info") or {}
                        if info.get("source") == key:
                            counterparty = info.get("destination")
                        elif info.get("destination") == key:
                            counterparty = info.get("source")
            entries.append(
                HistoryEntry(
                    chain=self.chain,
                    txid=signature,
                    block_height=item.get("slot"),
                    block_time=item.get("blockTime"),
                    direction=direction,
                    counterparty=counterparty,
                    amount=amount,
                    fee=fee,
                )
            )
        return entries

    def get_block_hash(self, height: int) -> str:
        payload = self.client.call(
            "getBlock",
            height,
            {
                "encoding": "json",
                "transactionDetails": "none",
                "rewards": False,
                "maxSupportedTransactionVersion": 0,
            },
        )
        if payload is None:
            raise ValidationError(f"slot {height} is not available on this node")
        return str(payload.get("blockhash", ""))

    def finalized_height(self) -> int | None:
        """The node's finalized slot, which is what a reorg cannot reach past."""
        try:
            return int(self.client.call("getSlot", {"commitment": "finalized"}))
        except RpcError:
            return super().finalized_height()

    def get_account_info(self, address: str) -> dict[str, Any]:
        key = sol_tx.pubkey(address)
        result = self.client.call("getAccountInfo", sol_tx.address_of(key), {"encoding": "base64"})
        if not result or not result.get("value"):
            raise ValidationError(f"account {address} does not exist on this node")
        return result["value"]

    def get_token_accounts(self, address: str) -> list[dict[str, Any]]:
        key = sol_tx.address_of(sol_tx.pubkey(address))
        result = self.client.call(
            "getTokenAccountsByOwner",
            key,
            {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
            {"encoding": "jsonParsed"},
        )
        return (result or {}).get("value") or []

    # -- writes -----------------------------------------------------------
    def broadcast_transaction(self, raw: bytes | str) -> str:
        encoded = base64.b64encode(raw).decode("ascii") if isinstance(raw, bytes) else raw
        return str(
            self.client.call(
                "sendTransaction",
                encoded,
                {"encoding": "base64", "preflightCommitment": "confirmed"},
            )
        )

    def call_readonly(
        self,
        target: str,
        data: str = "",
        *,
        accounts: Sequence[tuple[str, bool, bool]] = (),
        payer: str | None = None,
        **kwargs: Any,
    ) -> ReadOnlyResult:
        """Simulate a program instruction without sending it.

        *accounts* are (address, is_signer, is_writable) triples. The payer only
        has to exist on the node; with sigVerify off and a replaced blockhash,
        no signature is needed.
        """
        program_id = sol_tx.pubkey(target)
        instruction = sol_tx.Instruction(
            program_id=program_id,
            accounts=tuple(
                sol_tx.AccountMeta(pubkey=sol_tx.pubkey(address), is_signer=signer, is_writable=writable)
                for address, signer, writable in accounts
            ),
            data=bytes.fromhex(data) if data else b"",
        )
        payer_key = sol_tx.pubkey(payer) if payer else bytes(32)
        message = sol_tx.compile_message(payer_key, [instruction], bytes(32))
        unsigned = sol_tx.unsigned_for_simulation(message)
        try:
            result = self.client.call(
                "simulateTransaction",
                unsigned.to_base64(),
                {
                    "encoding": "base64",
                    "sigVerify": False,
                    "replaceRecentBlockhash": True,
                    "commitment": "processed",
                },
            )
        except RpcError as exc:
            raise CapabilityError(
                f"the node refused the simulation: {exc.message}. "
                "A payer account that exists on the node is usually what is missing"
            ) from None
        value = (result or {}).get("value") or {}
        return_data = (value.get("returnData") or {}).get("data") or ""
        return ReadOnlyResult(
            chain=self.chain,
            target=target,
            method="simulateTransaction",
            output=str(return_data),
            decoded={
                "err": value.get("err"),
                "logs": value.get("logs") or [],
                "units_consumed": value.get("unitsConsumed"),
            },
            note="simulated against your own node with sigVerify off; nothing was sent",
        )

    # -- indexer ----------------------------------------------------------
    def block_bundle(self, height: int) -> BlockBundle:
        payload = self.client.call(
            "getBlock",
            height,
            {
                "encoding": "jsonParsed",
                "transactionDetails": "full",
                "rewards": False,
                "maxSupportedTransactionVersion": 0,
            },
        )
        if payload is None:
            raise ValidationError(f"slot {height} is not available on this node")
        block = Block(
            chain=self.chain,
            height=height,
            hash=payload.get("blockhash", ""),
            parent_hash=payload.get("previousBlockhash"),
            timestamp=payload.get("blockTime"),
            tx_count=len(payload.get("transactions") or []),
        )
        transactions: list[NormalizedTransaction] = []
        token_transfers: list[TokenTransfer] = []
        for entry in payload.get("transactions") or []:
            transaction = entry.get("transaction") or {}
            meta = entry.get("meta") or {}
            signatures = transaction.get("signatures") or []
            if not signatures:
                continue
            message = transaction.get("message") or {}
            keys = [
                item["pubkey"] if isinstance(item, dict) else item
                for item in message.get("accountKeys") or []
            ]
            transfers: list[tuple[str, int]] = []
            for instruction in message.get("instructions") or []:
                parsed = instruction.get("parsed")
                if not isinstance(parsed, dict):
                    continue
                if parsed.get("type") == "transfer" and instruction.get("program") == "system":
                    info = parsed.get("info") or {}
                    if info.get("source") and info.get("destination"):
                        transfers.append((info["destination"], int(info.get("lamports", 0))))
            spl = spl_transfers_from_instructions(message.get("instructions") or ())
            for inner in meta.get("innerInstructions") or ():
                spl.extend(
                    spl_transfers_from_instructions((inner or {}).get("instructions") or ())
                )
            for position, movement in enumerate(spl):
                token_transfers.append(movement.as_transfer(txid=signatures[0], log_index=position))
            transactions.append(
                NormalizedTransaction(
                    txid=signatures[0],
                    from_address=keys[0] if keys else None,
                    to_address=transfers[0][0] if transfers else None,
                    value=sum(amount for _, amount in transfers),
                    fee=int(meta.get("fee", 0)),
                    status="failed" if meta.get("err") else "confirmed",
                    block_height=height,
                    block_time=block.timestamp,
                    outputs=tuple(transfers),
                    extra={"err": meta.get("err"), "log_count": len(meta.get("logMessages") or [])},
                )
            )
        return BlockBundle(
            block=block,
            transactions=tuple(transactions),
            token_transfers=tuple(token_transfers),
        )

    # -- tokens -----------------------------------------------------------
    def token_metadata(self, address: str) -> TokenInfo | None:
        """Read a mint account: decimals and supply come from the node.

        A mint with zero decimals and a supply of one is an NFT by SPL
        convention, and that is all this claims: the name, symbol and image of a
        Metaplex-style NFT live in a separate metadata account owned by the
        Metaplex program, and this adapter does not fetch them. The README says
        so rather than showing a blank name as if the token had none.
        """
        try:
            payload = self.client.call("getAccountInfo", address, {"encoding": "jsonParsed"})
        except RpcError:
            return None
        value = (payload or {}).get("value") or {}
        data = value.get("data")
        if not isinstance(data, dict):
            return None
        parsed = data.get("parsed") or {}
        info = parsed.get("info") or {}
        if data.get("program") != "spl-token" or not info:
            return None
        decimals = int(info.get("decimals", 0))
        supply = str(info.get("supply", "0"))
        standard = SPL_NFT if decimals == 0 and supply == "1" else SPL_TOKEN
        return TokenInfo(
            address=address,
            standard=standard,
            symbol=None,
            name=None,
            decimals=decimals,
            total_supply=supply,
            source="node (getAccountInfo jsonParsed)",
            extra={
                "mint_authority": info.get("mintAuthority"),
                "note": "Metaplex metadata is a separate account this adapter does not read",
            },
        )
