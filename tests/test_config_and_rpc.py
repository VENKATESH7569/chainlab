"""Endpoint policy, configuration and the JSON-RPC client."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chainlab.config import load_config, write_example_config
from chainlab.errors import ConfigError, PolicyError, RpcError, TransportError
from chainlab.rpc import BLOCKED_HOST_PATTERNS, JsonRpcClient, check_endpoint


def test_local_endpoint_is_accepted() -> None:
    assert check_endpoint("http://127.0.0.1:8545").host == "127.0.0.1"
    assert check_endpoint("http://localhost:8332").port == 8332
    assert check_endpoint("http://[::1]:8899").host == "::1"


@pytest.mark.parametrize(
    "url",
    [
        "https://mainnet.infura.io/v3/abcdef",
        "https://eth-mainnet.g.alchemy.com/v2/key",
        "https://api.etherscan.io/api",
        "https://api.bscscan.com/api",
        "https://public-api.solscan.io",
        "https://mempool.space/api",
        "https://rpc.ankr.com/eth",
        "https://quicknode.com/xyz",
    ],
)
def test_hosted_providers_and_explorers_are_refused_even_with_permission(url: str) -> None:
    with pytest.raises(PolicyError):
        check_endpoint(url, allow_nonlocal=True)


def test_other_schemes_are_refused() -> None:
    with pytest.raises(PolicyError):
        check_endpoint("ftp://127.0.0.1:21")
    with pytest.raises(PolicyError):
        check_endpoint("ws://127.0.0.1:8546")


def test_missing_scheme_is_refused() -> None:
    with pytest.raises(PolicyError):
        check_endpoint("127.0.0.1:8545")


def test_remote_node_needs_permission() -> None:
    with pytest.raises(PolicyError):
        check_endpoint("http://192.168.1.10:8545")
    assert check_endpoint("http://192.168.1.10:8545", allow_nonlocal=True).host == "192.168.1.10"


def test_bad_port_is_reported() -> None:
    with pytest.raises(PolicyError):
        check_endpoint("http://127.0.0.1:notaport")


def test_client_refuses_at_construction() -> None:
    with pytest.raises(PolicyError):
        JsonRpcClient("https://api.etherscan.io/api")


def test_cookie_file_auth(tmp_path: Path) -> None:
    cookie = tmp_path / ".cookie"
    cookie.write_text("__cookie__:secretvalue\n", encoding="utf-8")
    client = JsonRpcClient("http://127.0.0.1:18443", cookie_file=str(cookie))
    assert client._auth is not None
    assert client._auth.startswith("Basic ")


def test_missing_cookie_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(TransportError):
        JsonRpcClient("http://127.0.0.1:18443", cookie_file=str(tmp_path / "nope"))


def test_malformed_cookie_file_is_reported(tmp_path: Path) -> None:
    cookie = tmp_path / ".cookie"
    cookie.write_text("no-colon-here", encoding="utf-8")
    with pytest.raises(TransportError):
        JsonRpcClient("http://127.0.0.1:18443", cookie_file=str(cookie))


def test_call_unpacks_the_result(monkeypatch: pytest.MonkeyPatch) -> None:
    client = JsonRpcClient("http://127.0.0.1:8545")
    monkeypatch.setattr(
        client, "_post", lambda payload: {"jsonrpc": "2.0", "id": payload["id"], "result": "0x1"}
    )
    assert client.call("eth_blockNumber") == "0x1"


def test_call_raises_rpc_error_with_the_method_name(monkeypatch: pytest.MonkeyPatch) -> None:
    client = JsonRpcClient("http://127.0.0.1:8545")
    monkeypatch.setattr(
        client,
        "_post",
        lambda payload: {
            "jsonrpc": "2.0",
            "id": payload["id"],
            "error": {"code": -32000, "message": "boom"},
        },
    )
    with pytest.raises(RpcError) as error:
        client.call("eth_call", {})
    assert error.value.method == "eth_call"
    assert error.value.code == -32000


def test_batch_keeps_the_order(monkeypatch: pytest.MonkeyPatch) -> None:
    client = JsonRpcClient("http://127.0.0.1:8545")

    def fake_post(payload):
        return [
            {"jsonrpc": "2.0", "id": item["id"], "result": item["method"] + "-result"}
            for item in reversed(payload)
        ]

    monkeypatch.setattr(client, "_post", fake_post)
    assert client.batch([("a", []), ("b", [])]) == ["a-result", "b-result"]


def test_empty_batch_makes_no_request() -> None:
    assert JsonRpcClient("http://127.0.0.1:8545").batch([]) == []


def test_config_defaults_are_local() -> None:
    config = load_config("/nonexistent/chainlab.json")
    assert config.chain("ethereum").endpoint == "http://127.0.0.1:8545"
    assert config.chain("bitcoin").endpoint == "http://127.0.0.1:18443"
    assert config.chain("solana").endpoint == "http://127.0.0.1:8899"
    assert config.chain("bnb").endpoint == "http://127.0.0.1:8546"


def test_config_file_overrides(tmp_path: Path) -> None:
    path = tmp_path / "chainlab.json"
    path.write_text(
        json.dumps(
            {
                "database": str(tmp_path / "x.sqlite3"),
                "chains": {"ethereum": {"endpoint": "http://127.0.0.1:9999"}},
            }
        ),
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.chain("ethereum").endpoint == "http://127.0.0.1:9999"
    assert config.database.endswith("x.sqlite3")


def test_environment_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAINLAB_ETHEREUM_ENDPOINT", "http://127.0.0.1:7777")
    monkeypatch.setenv("CHAINLAB_DATABASE", str(tmp_path / "env.sqlite3"))
    config = load_config("/nonexistent/chainlab.json")
    assert config.chain("ethereum").endpoint == "http://127.0.0.1:7777"
    assert config.database.endswith("env.sqlite3")


def test_bad_json_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "chainlab.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_example_config_only_names_local_endpoints(tmp_path: Path) -> None:
    path = write_example_config(tmp_path / "chainlab.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    for entry in payload["chains"].values():
        assert entry["endpoint"].startswith("http://127.0.0.1:")
        assert entry["allow_nonlocal"] is False


def test_describe_hides_credentials() -> None:
    config = load_config("/nonexistent/chainlab.json")
    described = config.chain("bitcoin").describe()
    assert "password" not in json.dumps(described)


def test_blocked_patterns_are_all_domains() -> None:
    for pattern in BLOCKED_HOST_PATTERNS:
        assert "." in pattern
        assert not pattern.startswith("http")
