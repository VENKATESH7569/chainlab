"""Helpers shared by the tests: a replaying RPC client and a fake adapter."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from chainlab.adapters.base import BlockBundle, ChainAdapter, NormalizedLog, NormalizedTransaction
from chainlab.chains import get_chain_spec
from chainlab.errors import RpcError
from chainlab.models import Balance, Block, Transaction
from chainlab.tokens import ERC20, TokenInfo, classify_log


@dataclass
class StubEndpoint:
    label: str = "recorded"


class RecordedClient:
    """Serves recorded JSON-RPC responses keyed by method and parameters."""

    def __init__(self, payload: dict[str, Any], label: str = "recorded") -> None:
        self.endpoint = StubEndpoint(label)
        self.recorded: dict[str, Any] = {}
        self.unmatched: list[tuple[str, list[Any]]] = []
        for entry in payload.get("calls", []):
            self.recorded[self._key(entry["method"], entry["params"])] = entry["result"]

    @classmethod
    def from_file(cls, path: str) -> RecordedClient:
        with open(path, encoding="utf-8") as handle:
            return cls(json.load(handle), label=path.split("/")[-1])

    @staticmethod
    def _key(method: str, params: Sequence[Any]) -> str:
        return method + "|" + json.dumps(list(params), sort_keys=True, default=str)

    def call(self, method: str, *params: Any) -> Any:
        key = self._key(method, list(params))
        if key not in self.recorded:
            self.unmatched.append((method, list(params)))
            raise RpcError(method, -32601, f"no recorded response for {method} {params}")
        return self.recorded[key]

    def batch(self, calls: Iterable[tuple[str, Sequence[Any]]]) -> list[Any]:
        return [self.call(method, *params) for method, params in calls]

    def close(self) -> None:
        return None


class FakeAdapter(ChainAdapter):
    """An adapter that produces deterministic blocks without a node."""

    kind = "evm"

    def __init__(self, chain: str = "ethereum", blocks: int = 3) -> None:
        super().__init__(get_chain_spec(chain), client=type("C", (), {"endpoint": StubEndpoint()})())
        self.blocks = blocks
        self.height = blocks - 1
        self.reorg_at: int | None = None
        # fork() changes every hash at and above a height, which is what a
        # reorg looks like from the node's side.
        self.fork_height: int | None = None
        self.generation = 0

    def capabilities(self) -> dict[str, str]:
        return {"blocks": "fake", "balance": "fake", "history": "indexer"}

    def get_block_height(self) -> int:
        return self.height

    def get_block(self, identifier: int | str) -> Block:
        height = int(identifier)
        return Block(
            chain=self.chain,
            height=height,
            hash=self._hash(height),
            parent_hash=self._hash(height - 1) if height else None,
            timestamp=1_700_000_000 + height * 12,
            tx_count=1,
            txids=(f"0xtx{height}",),
        )

    def fork(self, height: int, new_height: int | None = None) -> None:
        """Simulate a reorg: new hashes from *height* up, optionally a longer chain."""
        self.fork_height = height
        self.generation += 1
        if new_height is not None:
            self.height = new_height

    def _hash(self, height: int) -> str:
        suffix = "ff" if self.reorg_at is not None and height >= self.reorg_at else "00"
        fork = (
            f"g{self.generation}"
            if self.fork_height is not None and height >= self.fork_height
            else ""
        )
        return f"0xblock{height}{suffix}{fork}"

    def get_block_hash(self, height: int) -> str:
        return self._hash(height)

    @property
    def finality_depth(self) -> int:
        return 2

    def get_transaction(self, txid: str) -> Transaction:
        height = int(txid.replace("0xtx", ""))
        return Transaction(
            chain=self.chain,
            txid=txid,
            block_height=height,
            block_time=1_700_000_000 + height * 12,
            from_address="0x" + "11" * 20,
            to_address="0x" + "22" * 20,
            value=10**18,
            fee=21000 * 10**9,
            status="confirmed",
        )

    def get_balance(self, address: str) -> Balance:
        return Balance(chain=self.chain, address=address, amount=5 * 10**18, height=self.height)

    def broadcast_transaction(self, raw: bytes | str) -> str:
        return "0xdeadbeef"

    def block_bundle(self, height: int) -> BlockBundle:
        block = self.get_block(height)
        forked = self.fork_height is not None and height >= self.fork_height
        transaction = NormalizedTransaction(
            txid=f"0xtx{height}" + (f"g{self.generation}" if forked else ""),
            from_address="0x" + "11" * 20,
            to_address="0x" + "22" * 20,
            value=10**18,
            fee=21000 * 10**9,
            status="confirmed",
            block_height=height,
            block_time=block.timestamp,
            outputs=(("0x" + "22" * 20, 10**18),) if height % 2 else (),
            extra={"type": "0x2"},
        )
        logs = (
            (
                NormalizedLog(
                    txid=f"0xtx{height}",
                    log_index=0,
                    address="0x" + "33" * 20,
                    topics=(
                        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
                        "0x000000000000000000000000" + "11" * 20,
                        "0x000000000000000000000000" + "22" * 20,
                    ),
                    data="0x" + (1000).to_bytes(32, "big").hex(),
                ),
            )
            if height == 2
            else ()
        )
        transfers = tuple(
            transfer
            for log in logs
            for transfer in classify_log(
                txid=log.txid,
                log_index=log.log_index,
                address=log.address,
                topics=log.topics,
                data=log.data,
            )
        )
        return BlockBundle(
            block=block, transactions=(transaction,), logs=logs, token_transfers=transfers
        )

    def token_metadata(self, address: str) -> TokenInfo | None:
        return TokenInfo(
            address=address,
            standard=ERC20,
            symbol="TST",
            name="Test Token",
            decimals=18,
            total_supply=str(1000),
            source="fake",
        )


class ReplayNode:
    """A JSON-RPC node on 127.0.0.1 that answers from a recorded fixture.

    It speaks real HTTP on a real socket, so a test that points chainlab at it
    exercises the whole path a user's request takes: the endpoint policy, the
    HTTP client, the JSON-RPC envelope and the adapter. Batches work. Unknown
    calls get a JSON-RPC "method not found" error, as a node would send.
    Set ``redirect_to`` to make every request answer with a 302 instead.
    """

    def __init__(self, payload: dict[str, Any]) -> None:
        import http.server
        import threading

        self.recorded: dict[str, Any] = {}
        for entry in payload.get("calls", []):
            self.recorded[RecordedClient._key(entry["method"], entry["params"])] = entry["result"]
        self.redirect_to: str | None = None
        self.requests: list[dict[str, Any]] = []
        node = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return None

            def do_POST(self) -> None:
                if node.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", node.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                node.requests.append({"headers": dict(self.headers), "body": body})
                answer = [node._answer(item) for item in body] if isinstance(body, list) else node._answer(body)
                raw = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def _answer(self, request: dict[str, Any]) -> dict[str, Any]:
        key = RecordedClient._key(request.get("method", ""), request.get("params") or [])
        if key in self.recorded:
            return {"jsonrpc": "2.0", "id": request.get("id"), "result": self.recorded[key]}
        return {
            "jsonrpc": "2.0",
            "id": request.get("id"),
            "error": {"code": -32601, "message": f"not recorded: {request.get('method')}"},
        }

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self) -> ReplayNode:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
