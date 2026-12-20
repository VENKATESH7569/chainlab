"""Bitcoin, through Bitcoin Core's own JSON-RPC.

What a Bitcoin node can answer: blocks, transactions, the UTXO set, raw
transaction broadcast. What it cannot answer is "give me the history of this
address" - there is no address index - so history comes from the local
indexer, and address balances come from `scantxoutset`, which scans the UTXO
set. That scan is exact and slow; the balance object says so in its note.

Bitcoin has no general smart contracts. This adapter exposes Bitcoin Script:
scripts are decoded and classified, and OP_RETURN outputs can be built.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from chainlab.adapters.base import BlockBundle, ChainAdapter, NormalizedTransaction
from chainlab.chains import ChainSpec
from chainlab.config import ChainConfig
from chainlab.errors import CapabilityError, RpcError, ValidationError
from chainlab.models import Balance, Block, HistoryEntry, ReadOnlyResult, Transaction
from chainlab.rpc import JsonRpcClient
from chainlab.tx import btc_tx
from chainlab.units import format_units

SATOSHIS = 10**8


def _satoshi(value: Any) -> int:
    """Bitcoin Core reports amounts as JSON numbers in BTC; convert exactly."""
    return int((Decimal(str(value)) * SATOSHIS).to_integral_value())


class BitcoinAdapter(ChainAdapter):
    kind = "bitcoin"

    def __init__(
        self,
        spec: ChainSpec,
        client: JsonRpcClient,
        network: str = "regtest",
        params: dict[str, object] | None = None,
    ) -> None:
        super().__init__(spec, client)
        self._network = network
        # A chain spec's own version bytes (Litecoin, Dogecoin, a fork) beat the
        # Bitcoin defaults; without them the named network is the answer.
        self._params = params

    @property
    def network(self) -> str:
        return self._network

    @classmethod
    def from_config(cls, spec: ChainSpec, config: ChainConfig) -> BitcoinAdapter:
        client = JsonRpcClient(
            config.endpoint,
            username=config.username,
            password=config.password,
            cookie_file=config.cookie_file,
            allow_nonlocal=config.allow_nonlocal,
        )
        network = config.extra.get("network") or spec.network
        params = spec.address_params if spec.address_versions else None
        return cls(
            spec,
            client,
            network=network if network in btc_tx.NETWORKS else "regtest",
            params=params,
        )

    # -- metadata ---------------------------------------------------------
    def capabilities(self) -> dict[str, str]:
        return {
            "blocks": "node (getblock / getblockhash)",
            "transactions": "node (getrawtransaction; needs txindex=1)",
            "balance": "node (scantxoutset over the UTXO set: exact, slow on mainnet)",
            "history": "indexer only: Bitcoin Core keeps no address index",
            "contracts": "Bitcoin Script only: decode, classify, OP_RETURN. No general smart contracts",
            "broadcast": "node (sendrawtransaction)",
            "signing": "local, secp256k1 + BIP143 (P2WPKH) and legacy (P2PKH, P2PK)",
        }

    def status(self) -> dict[str, Any]:
        info = self.client.call("getblockchaininfo")
        return {
            "chain": self.chain,
            "height": info.get("blocks", 0),
            "headers": info.get("headers", 0),
            "endpoint": self.endpoint,
            "network": info.get("chain", self.network),
            "verification_progress": info.get("verificationprogress"),
            "pruned": info.get("pruned", False),
        }

    # -- reads ------------------------------------------------------------
    def get_block_height(self) -> int:
        return int(self.client.call("getblockcount"))

    def get_block(self, identifier: int | str) -> Block:
        block_hash = (
            self.client.call("getblockhash", identifier) if isinstance(identifier, int) else identifier
        )
        payload = self.client.call("getblock", block_hash, 1)
        transactions = payload.get("tx") or []
        return Block(
            chain=self.chain,
            height=int(payload["height"]),
            hash=payload["hash"],
            parent_hash=payload.get("previousblockhash"),
            timestamp=payload.get("time"),
            tx_count=len(transactions),
            txids=tuple(transactions),
        )

    def get_transaction(self, txid: str) -> Transaction:
        try:
            payload = self.client.call("getrawtransaction", txid, True)
        except RpcError as exc:
            raise ValidationError(
                f"cannot read {txid} from your node: {exc.message}. "
                "Set txindex=1 in bitcoin.conf and restart, or pass the block hash."
            ) from None
        outputs = payload.get("vout") or []
        to_address = None
        value = 0
        for output in outputs:
            value += _satoshi(output.get("value", 0))
            script = output.get("scriptPubKey") or {}
            if to_address is None and script.get("address"):
                to_address = script["address"]
        block_height = None
        if payload.get("blockhash"):
            header = self.client.call("getblockheader", payload["blockhash"])
            block_height = header.get("height")
        return Transaction(
            chain=self.chain,
            txid=txid,
            block_height=block_height,
            block_time=payload.get("blocktime") or payload.get("time"),
            from_address=None,
            to_address=to_address,
            value=value,
            fee=None,
            status="confirmed" if payload.get("confirmations", 0) > 0 else "pending",
            raw=payload,
        )

    def get_balance(self, address: str) -> Balance:
        script = btc_tx.address_to_script_pubkey(address, self.network, self._params)
        result = self.client.call("scantxoutset", "start", [f"addr({address})"])
        if not result or not result.get("success", True):
            raise ValidationError(f"scantxoutset could not scan for {address}")
        amount = _satoshi(result.get("total_amount", 0))
        return Balance(
            chain=self.chain,
            address=address,
            amount=amount,
            height=result.get("height"),
            note=(
                f"{format_units(amount, self.spec.decimals)} {self.spec.symbol}; "
                f"script type {btc_tx.classify_script(script)}; "
                "scantxoutset scans the whole UTXO set, so it is exact but slow on mainnet"
            ),
        )

    def get_block_hash(self, height: int) -> str:
        return str(self.client.call("getblockhash", height))

    def finalized_height(self) -> int | None:
        height = self.get_block_height()
        depth = max(1, self.finality_depth)
        return max(0, height - depth + 1)

    def get_utxos(self, address: str) -> list[dict[str, Any]]:
        btc_tx.address_to_script_pubkey(address, self.network, self._params)
        result = self.client.call("scantxoutset", "start", [f"addr({address})"])
        unspents = (result or {}).get("unspents") or []
        return [
            {
                "txid": item["txid"],
                "vout": item["vout"],
                "value": _satoshi(item["amount"]),
                "height": item.get("height"),
            }
            for item in unspents
        ]

    def get_history(self, address: str, limit: int = 25) -> list[HistoryEntry]:
        raise CapabilityError(
            "Bitcoin Core keeps no address index, so history comes from the local indexer: "
            f"run `chainlab index run --chain {self.chain}` and then "
            f"`chainlab analysis address --chain {self.chain} --address {address}`"
        )

    def call_readonly(self, target: str, data: str = "", **kwargs: Any) -> ReadOnlyResult:
        """Read a Bitcoin script: its type, its disassembly, its address."""
        try:
            script = btc_tx.address_to_script_pubkey(target, self.network, self._params)
        except ValidationError:
            try:
                script = bytes.fromhex(target)
            except ValueError:
                raise ValidationError("pass an address or a hex script") from None
        kind = btc_tx.classify_script(script)
        return ReadOnlyResult(
            chain=self.chain,
            target=target,
            method="script",
            output=script.hex(),
            decoded={
                "type": kind,
                "address": btc_tx.script_pubkey_to_address(script, self.network, self._params),
                "asm": btc_tx.decode_script(script),
            },
            note="Bitcoin has no read-only contract call; this reads a Bitcoin Script instead",
        )

    def get_mempool_info(self) -> dict[str, Any]:
        return self.client.call("getmempoolinfo")

    # -- writes -----------------------------------------------------------
    def broadcast_transaction(self, raw: bytes | str) -> str:
        payload = raw.hex() if isinstance(raw, bytes) else raw
        return str(self.client.call("sendrawtransaction", payload))

    # -- indexer ----------------------------------------------------------
    def block_bundle(self, height: int, *, resolve_inputs: bool = False) -> BlockBundle:
        block_hash = self.client.call("getblockhash", height)
        payload = self.client.call("getblock", block_hash, 2)
        block = Block(
            chain=self.chain,
            height=int(payload["height"]),
            hash=payload["hash"],
            parent_hash=payload.get("previousblockhash"),
            timestamp=payload.get("time"),
            tx_count=len(payload.get("tx") or []),
        )
        transactions: list[NormalizedTransaction] = []
        for item in payload.get("tx") or []:
            outputs = tuple(
                (
                    (out.get("scriptPubKey") or {}).get("address") or "",
                    _satoshi(out.get("value", 0)),
                )
                for out in item.get("vout") or []
            )
            from_address = None
            if resolve_inputs and item.get("vin"):
                from_address = self._resolve_input_address(item["vin"][0])
            transactions.append(
                NormalizedTransaction(
                    txid=item["txid"],
                    from_address=from_address,
                    to_address=outputs[0][0] if outputs else None,
                    value=sum(value for _, value in outputs),
                    fee=None,
                    status="confirmed",
                    block_height=block.height,
                    block_time=block.timestamp,
                    outputs=tuple((address, value) for address, value in outputs if address),
                    extra={"coinbase": "coinbase" in (item.get("vin") or [{}])[0]},
                )
            )
        return BlockBundle(block=block, transactions=tuple(transactions))

    def _resolve_input_address(self, vin: dict[str, Any]) -> str | None:
        """Look up the previous output's address. Needs txindex=1."""
        try:
            previous = self.client.call("getrawtransaction", vin["txid"], True)
        except (RpcError, KeyError):
            return None
        try:
            output = previous["vout"][vin["vout"]]
        except (KeyError, IndexError):
            return None
        return (output.get("scriptPubKey") or {}).get("address")
