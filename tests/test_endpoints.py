"""Several endpoints per chain: fallback, provenance and quorum.

These are the tests a reader should check if they want to know whether
"fallback" and "quorum" are real or a promise: a dead endpoint in front of a
live one, a hosted provider in the list, two nodes that disagree, and a
write method aimed at quorum mode.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from chainlab.adapters import create_adapter
from chainlab.chains import CHAIN_SPECS
from chainlab.config import MAX_ENDPOINTS, ChainConfig, Config, load_config
from chainlab.endpoints import (
    AllEndpointsFailed,
    FallbackClient,
    Quorum,
    build_clients,
    digest,
    quorum_call,
)
from chainlab.errors import ConfigError, PolicyError, RpcError, TransportError
from chainlab.rpc import JsonRpcClient
from tests.support import ReplayNode, StubEndpoint

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(kind: str, name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / kind / name).read_text(encoding="utf-8"))


class StubClient:
    """A client with a fixed answer, or a fixed failure, and a call log."""

    def __init__(self, label: str, *, result: Any = None, error: Exception | None = None) -> None:
        self.endpoint = StubEndpoint(label)
        self.result = result
        self.error = error
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def call(self, method: str, *params: Any) -> Any:
        self.calls.append((method, params))
        if self.error is not None:
            raise self.error
        return self.result

    def batch(self, calls: Any) -> list[Any]:
        return [self.call(method, *params) for method, params in calls]

    def close(self) -> None:
        return None


def _config(tmp_path: Path, chains: dict[str, Any]) -> Config:
    path = tmp_path / "chainlab.json"
    path.write_text(json.dumps({"chains": chains}), encoding="utf-8")
    return load_config(path)


# -- configuration --------------------------------------------------------
def test_a_chain_can_list_several_endpoints(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        {"ethereum": {"endpoints": ["http://127.0.0.1:8545", "http://127.0.0.1:8555"]}},
    )
    chain = config.chain("ethereum")
    assert chain.endpoints == ("http://127.0.0.1:8545", "http://127.0.0.1:8555")
    assert chain.endpoint == "http://127.0.0.1:8545"
    assert chain.describe()["endpoints"] == ["http://127.0.0.1:8545", "http://127.0.0.1:8555"]


def test_one_endpoint_still_works_and_is_a_one_item_list(tmp_path: Path) -> None:
    config = _config(tmp_path, {"ethereum": {"endpoint": "http://127.0.0.1:9999"}})
    assert config.chain("ethereum").endpoints == ("http://127.0.0.1:9999",)


def test_the_environment_can_replace_the_list(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CHAINLAB_ETHEREUM_ENDPOINTS", "http://127.0.0.1:7001, http://127.0.0.1:7002")
    config = _config(tmp_path, {"ethereum": {"endpoint": "http://127.0.0.1:9999"}})
    assert config.chain("ethereum").endpoints == ("http://127.0.0.1:7001", "http://127.0.0.1:7002")


@pytest.mark.parametrize(
    "entry, message",
    [
        ({"endpoints": []}, "non-empty list"),
        ({"endpoints": ["http://127.0.0.1:1", "http://127.0.0.1:1"]}, "listed twice"),
        ({"endpoints": [f"http://127.0.0.1:{port}" for port in range(1, MAX_ENDPOINTS + 2)]}, "at most"),
        ({"endpoints": ["http://127.0.0.1:1", 5]}, "non-empty string"),
    ],
)
def test_a_bad_endpoint_list_is_refused_by_name(
    tmp_path: Path, entry: dict[str, Any], message: str
) -> None:
    with pytest.raises(ConfigError) as caught:
        _config(tmp_path, {"ethereum": entry})
    assert message in str(caught.value)


# -- fallback -------------------------------------------------------------
def test_the_first_endpoint_that_answers_wins_and_the_others_are_recorded() -> None:
    dead = StubClient("127.0.0.1:8545", error=TransportError("cannot reach 127.0.0.1:8545"))
    live = StubClient("127.0.0.1:8546", result="0x2a")
    client = FallbackClient([dead, live], chain="ethereum")

    assert client.call("eth_blockNumber") == "0x2a"
    assert client.answered_by == "127.0.0.1:8546"
    assert [attempt.endpoint for attempt in client.attempts] == ["127.0.0.1:8545", "127.0.0.1:8546"]
    assert [attempt.ok for attempt in client.attempts] == [False, True]
    assert "cannot reach" in (client.attempts[0].error or "")
    assert client.provenance()["answered_by"] == "127.0.0.1:8546"


def test_a_json_rpc_error_also_falls_back() -> None:
    """A node that is behind answers "block not found"; the next one is asked."""
    behind = StubClient("127.0.0.1:8545", error=RpcError("eth_getBlockByNumber", -32000, "not found"))
    synced = StubClient("127.0.0.1:8546", result={"number": "0x1"})
    client = FallbackClient([behind, synced], chain="ethereum")
    assert client.call("eth_getBlockByNumber", hex(1), False) == {"number": "0x1"}
    assert client.answered_by == "127.0.0.1:8546"


def test_a_hosted_provider_in_the_list_is_refused_not_skipped() -> None:
    with pytest.raises(PolicyError) as caught:
        build_clients(ChainConfig(key="ethereum", endpoints=("https://mainnet.infura.io/v3/x",)))
    assert "infura" in str(caught.value)


def test_every_endpoint_failing_says_so_with_each_reason() -> None:
    first = StubClient("127.0.0.1:8545", error=TransportError("refused"))
    second = StubClient("127.0.0.1:8546", error=TransportError("timed out"))
    client = FallbackClient([first, second], chain="ethereum")
    with pytest.raises(AllEndpointsFailed) as caught:
        client.call("eth_blockNumber")
    message = str(caught.value)
    assert "127.0.0.1:8545" in message and "refused" in message
    assert "127.0.0.1:8546" in message and "timed out" in message
    assert client.answered_by is None


@pytest.mark.loopback
def test_an_adapter_with_two_endpoints_reads_through_the_live_one() -> None:
    payload = _fixture("ethereum", "devnet.json")
    with ReplayNode(payload) as node:
        # Port 1 is closed on any normal machine: the first endpoint cannot answer.
        config = ChainConfig(
            key="ethereum", endpoints=("http://127.0.0.1:1", node.url)
        )
        adapter = create_adapter("ethereum", config, CHAIN_SPECS)
        assert adapter.get_block_height() > 0
        provenance = adapter.provenance()
        assert provenance["endpoints"] == ["127.0.0.1:1", node.url.split("//")[1]]
        assert provenance["endpoint"] == node.url.split("//")[1]
        assert provenance["attempts"][0]["ok"] is False
        assert provenance["attempts"][1]["ok"] is True


# -- quorum ---------------------------------------------------------------
def test_quorum_reports_agreement() -> None:
    a = StubClient("127.0.0.1:8545", result={"number": "0x1", "hash": "0xabc"})
    b = StubClient("127.0.0.1:8546", result={"hash": "0xabc", "number": "0x1"})
    quorum = quorum_call("ethereum", "eth_getBlockByNumber", [hex(1), False], clients=[a, b])
    assert isinstance(quorum, Quorum)
    assert quorum.participants == 2
    assert quorum.answered == 2
    assert quorum.agree is True
    assert len(quorum.groups) == 1
    assert quorum.as_dict()["agree"] is True


def test_quorum_reports_disagreement_and_who_is_out() -> None:
    good = StubClient("127.0.0.1:8545", result={"hash": "0xabc", "number": "0x1"})
    stale = StubClient("127.0.0.1:8546", result={"hash": "0xdef", "number": "0x1"})
    quorum = quorum_call("ethereum", "eth_getBlockByNumber", [hex(1), False], clients=[good, stale])
    assert quorum.agree is False
    assert quorum.groups[digest({"hash": "0xabc", "number": "0x1"})] == ["127.0.0.1:8545"]
    assert quorum.groups[digest({"hash": "0xdef", "number": "0x1"})] == ["127.0.0.1:8546"]


def test_quorum_with_one_answer_is_inconclusive_not_agreement() -> None:
    live = StubClient("127.0.0.1:8545", result="0x2a")
    down = StubClient("127.0.0.1:8546", error=TransportError("refused"))
    quorum = quorum_call("ethereum", "eth_blockNumber", clients=[live, down])
    assert quorum.answered == 1
    assert quorum.agree is None
    assert "refused" in (quorum.answers[1].error or "")


def test_quorum_refuses_a_write_method_before_calling_anything() -> None:
    a = StubClient("127.0.0.1:8545", result="0x1")
    with pytest.raises(PolicyError) as caught:
        quorum_call("ethereum", "eth_sendRawTransaction", ["0xdead"], clients=[a])
    assert "read-only" in str(caught.value)
    assert a.calls == []


def test_quorum_needs_an_endpoint() -> None:
    with pytest.raises(ConfigError):
        quorum_call("ethereum", "eth_blockNumber", clients=[])


@pytest.mark.loopback
def test_quorum_against_a_real_socket() -> None:
    payload = _fixture("ethereum", "devnet.json")
    with ReplayNode(payload) as first, ReplayNode(payload) as second:
        clients = [JsonRpcClient(first.url), JsonRpcClient(second.url)]
        quorum = quorum_call("ethereum", "eth_blockNumber", clients=clients)
        assert quorum.agree is True
        assert quorum.answered == 2
