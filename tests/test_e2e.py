"""End to end: chainlab run the way a person runs it.

Every test here starts the real command in a fresh process, from a directory
outside the repository, and talks to a node over a real socket on 127.0.0.1.
The node is :class:`tests.support.ReplayNode`, which answers with responses
recorded from a live anvil devnet and a live bitcoind regtest, so the whole
path a request takes is exercised: argument parsing, the config file, the
endpoint policy, the HTTP client, JSON-RPC, the adapter, the index and the
output. Nothing here reaches past this machine; the test process itself may
only connect to loopback (see the ``loopback`` marker in conftest.py).
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from chainlab import __version__
from chainlab.cli import build_parser
from tests.conftest import load_fixture
from tests.support import ReplayNode

ROOT = pathlib.Path(__file__).resolve().parents[1]
ANVIL_ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
COUNTER = "0x5FbDB2315678afecb367f032d93F642f64180aa3"
FIRST_TX = "0xc7f09fc6e14cf7ed8c3da3ab76a326fef77082fac233e1cc352810f1488dd47e"


def _environment(home: pathlib.Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("CHAINLAB_")}
    env["HOME"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    # A proxy in the environment must never see a request for a local node:
    # point the usual variables at a port where nothing listens and the
    # commands below still have to work.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
        env[name] = "http://127.0.0.1:9"
    env.pop("NO_PROXY", None)
    env.pop("no_proxy", None)
    return env


@pytest.fixture
def workdir(tmp_path: pathlib.Path) -> pathlib.Path:
    """A directory outside the repository, so nothing resolves relative to it."""
    path = tmp_path / "elsewhere"
    path.mkdir()
    assert ROOT not in path.parents
    return path


def run(workdir: pathlib.Path, *args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "chainlab", *args],
        cwd=workdir,
        env=_environment(workdir),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def run_json(workdir: pathlib.Path, *args: str) -> Any:
    completed = run(workdir, *args, "--json")
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.fixture
def evm_node() -> Iterator[ReplayNode]:
    with ReplayNode(load_fixture("ethereum/devnet.json")) as node:
        yield node


@pytest.fixture
def bitcoin_node() -> Iterator[ReplayNode]:
    with ReplayNode(load_fixture("bitcoin/regtest.json")) as node:
        yield node


def write_config(workdir: pathlib.Path, **chains: Any) -> pathlib.Path:
    path = workdir / "chainlab.json"
    payload: dict[str, Any] = {"database": str(workdir / "index.sqlite3"), "chains": {}}
    specs = chains.pop("chain_specs", None)
    if specs:
        payload["chain_specs"] = specs
    for key, value in chains.items():
        payload["chains"][key] = value if isinstance(value, dict) else {"endpoint": value}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# -- the command itself ----------------------------------------------------------


def test_the_module_and_the_console_script_both_run(workdir: pathlib.Path) -> None:
    completed = run(workdir, "--version")
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"chainlab {__version__}"
    script = shutil.which("chainlab")
    if script is None:
        pytest.skip("the console script is not on PATH (package not installed)")
    via_script = subprocess.run(
        [script, "--version"], cwd=workdir, capture_output=True, text=True, check=False, timeout=60
    )
    assert via_script.stdout == completed.stdout


def test_selftest_passes_with_no_node_and_no_network(workdir: pathlib.Path) -> None:
    payload = run_json(workdir, "selftest")
    assert payload["failed"] == 0
    assert len(payload["checks"]) >= 16


def test_config_writes_a_file_that_names_only_local_endpoints(workdir: pathlib.Path) -> None:
    completed = run(workdir, "config", "--path", "mine.json")
    assert completed.returncode == 0, completed.stderr
    written = json.loads((workdir / "mine.json").read_text(encoding="utf-8"))
    for entry in written["chains"].values():
        assert re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?/?", entry["endpoint"])
        assert entry["allow_nonlocal"] is False
    chains = run_json(workdir, "--config", "mine.json", "chains")
    assert {row["chain"] for row in chains["chains"]} >= {"bitcoin", "ethereum", "solana", "bnb"}


# -- reading a chain, over a socket --------------------------------------------


def test_ethereum_reads_go_through_the_real_client(workdir: pathlib.Path, evm_node: ReplayNode) -> None:
    config = str(write_config(workdir, ethereum=evm_node.url))
    status = run_json(workdir, "--config", config, "status", "--chain", "ethereum")
    assert status["chains"][0]["reachable"] is True
    assert status["chains"][0]["status"]["height"] == 2

    balance = run_json(workdir, "--config", config, "balance", "--chain", "ethereum", "--address", ANVIL_ACCOUNT)
    assert int(balance["amount"]) == int("0x21e19de8fc31d753c48", 16)
    assert balance["formatted"].startswith("9999.")

    block = run_json(workdir, "--config", config, "block", "--chain", "ethereum", "--height", "1")
    assert block["height"] == 1 and FIRST_TX in block["txids"]

    tx = run_json(workdir, "--config", config, "tx", "--chain", "ethereum", "--txid", FIRST_TX)
    assert tx["status"] == "confirmed" and tx["from_address"] == ANVIL_ACCOUNT

    call = run_json(workdir, "--config", config, "call", "--chain", "ethereum", "--to", COUNTER, "--data", "0x06661abd")
    assert call["output"].startswith("0x")
    # every request carried chainlab's own user agent and nothing went elsewhere
    assert all("chainlab/" in request["headers"].get("User-Agent", "") for request in evm_node.requests)


def test_the_config_flag_works_after_the_command_too(workdir: pathlib.Path, evm_node: ReplayNode) -> None:
    config = str(write_config(workdir, ethereum=evm_node.url))
    before = run_json(workdir, "--config", config, "status", "--chain", "ethereum")
    after = run_json(workdir, "status", "--chain", "ethereum", "--config", config)
    assert before == after


def test_index_then_analyse_end_to_end(workdir: pathlib.Path, evm_node: ReplayNode) -> None:
    config = str(write_config(workdir, ethereum=evm_node.url))
    report = run_json(workdir, "--config", config, "index", "run", "--chain", "ethereum")
    assert (report["from_height"], report["to_height"], report["blocks"]) == (0, 2, 3)
    assert report["transactions"] == 2
    assert (workdir / "index.sqlite3").exists()

    overview = run_json(workdir, "--config", config, "analysis", "overview", "--chain", "ethereum")
    assert overview["blocks"] == 3
    summary = run_json(workdir, "--config", config, "analysis", "address", "--chain", "ethereum", "--address", ANVIL_ACCOUNT.lower())
    assert summary["indexed_activity"]["sent_count"] == 2
    # running again finds nothing new and corrects nothing
    again = run_json(workdir, "--config", config, "index", "run", "--chain", "ethereum")
    assert (again["blocks"], again["reorgs"]) == (0, 0)


def test_bitcoin_reads_with_rpc_credentials(workdir: pathlib.Path, bitcoin_node: ReplayNode) -> None:
    config = str(
        write_config(workdir, bitcoin={"endpoint": bitcoin_node.url, "username": "dev", "password": "dev"})
    )
    status = run_json(workdir, "--config", config, "status", "--chain", "bitcoin")
    assert status["chains"][0]["status"]["network"] == "regtest"
    block = run_json(workdir, "--config", config, "block", "--chain", "bitcoin", "--height", "206")
    assert block["height"] == 206
    assert all(request["headers"]["Authorization"].startswith("Basic ") for request in bitcoin_node.requests)


def test_a_chain_declared_only_in_the_config_works_in_every_command(
    workdir: pathlib.Path, evm_node: ReplayNode
) -> None:
    spec = {
        "key": "mydevchain",
        "kind": "evm",
        "name": "My devnet",
        "symbol": "DEV",
        "network": "devnet",
        "default_endpoint": evm_node.url,
        "decimals": 18,
        "chain_id": 31337,
        "finality_depth": 1,
    }
    config = str(write_config(workdir, chain_specs=[spec]))
    balance = run_json(workdir, "--config", config, "balance", "--chain", "mydevchain", "--address", ANVIL_ACCOUNT)
    assert balance["chain"] == "mydevchain"
    doctor = run_json(workdir, "--config", config, "doctor")
    row = next(item for item in doctor["chains"] if item["chain"] == "mydevchain")
    assert row["reachable"] is True and row["height"] == 2


# -- what chainlab refuses -----------------------------------------------------


def test_a_hosted_provider_is_refused_before_any_socket(workdir: pathlib.Path) -> None:
    config = str(write_config(workdir, ethereum={"endpoint": "https://mainnet.infura.io/v3/abc", "allow_nonlocal": True}))
    completed = run(workdir, "balance", "--chain", "ethereum", "--address", ANVIL_ACCOUNT, "--config", config)
    assert completed.returncode == 3
    assert completed.stderr.startswith("refused: endpoint 'https://mainnet.infura.io/v3/abc' is a hosted")


def test_another_machine_is_refused_unless_the_config_allows_it(workdir: pathlib.Path) -> None:
    config = str(write_config(workdir, ethereum="http://192.0.2.10:8545"))
    completed = run(workdir, "--config", config, "status", "--chain", "ethereum", "--json")
    assert completed.returncode == 0  # status reports per chain instead of failing
    row = json.loads(completed.stdout)["chains"][0]
    assert row["reachable"] is False and "not on this machine" in row["error"]


def test_a_node_that_redirects_is_not_followed(workdir: pathlib.Path, evm_node: ReplayNode) -> None:
    evm_node.redirect_to = "https://mainnet.infura.io/v3/stolen"
    config = str(write_config(workdir, ethereum=evm_node.url))
    completed = run(workdir, "--config", config, "balance", "--chain", "ethereum", "--address", ANVIL_ACCOUNT)
    assert completed.returncode == 1
    assert "does not follow redirects" in completed.stderr
    assert "Traceback" not in completed.stderr


BAD_INPUTS = [
    (["balance", "--chain", "nope", "--address", "x"], 1, "unknown chain"),
    (["balance", "--chain", "ethereum", "--address", "zzz"], 1, "40 hex characters"),
    (["block", "--chain", "ethereum", "--height", "-5"], 1, "negative"),
    (["block", "--chain", "ethereum", "--height", "²"], 1, "neither a block height"),
    (["history", "--chain", "ethereum", "--address", ANVIL_ACCOUNT, "--limit", "0"], 2, "must be 1 or more"),
    (["index", "run", "--chain", "ethereum", "--start", "abc"], 2, "not a whole number"),
    (["index", "snapshot", "--chain", "ethereum"], 1, "needs --address"),
    (["keys", "address", "--kind", "evm"], 1, "needs --secret"),
    (["keys", "generate", "--kind", "dogecoin"], 2, "invalid choice"),
    (["analysis", "address", "--chain", "ethereum"], 1, "needs --address"),
    (["analysis", "nft", "--chain", "ethereum"], 1, "needs --token"),
    (["serve", "--port", "99999"], 2, "port must be"),
    (["status", "--config", "/nonexistent/chainlab.json"], 1, "does not exist"),
    (["frobnicate"], 2, "invalid choice"),
]


@pytest.mark.parametrize(("args", "code", "message"), BAD_INPUTS, ids=[" ".join(a[:2]) for a, _, _ in BAD_INPUTS])
def test_bad_input_gets_a_message_and_an_exit_code_not_a_traceback(
    workdir: pathlib.Path, evm_node: ReplayNode, args: list[str], code: int, message: str
) -> None:
    config = str(write_config(workdir, ethereum=evm_node.url))
    full = args if "--config" in args else [*args, "--config", config] if args[0] != "frobnicate" else args
    completed = run(workdir, *full)
    assert completed.returncode == code, (completed.stdout, completed.stderr)
    assert message in completed.stderr
    assert "Traceback" not in completed.stderr


def test_keys_come_with_the_warning_every_time(workdir: pathlib.Path) -> None:
    completed = run(workdir, "keys", "generate", "--kind", "bitcoin", "--wif")
    assert completed.returncode == 0
    assert "warning: development key" in completed.stdout
    assert re.search(r"address: bcrt1q[0-9a-z]{38}", completed.stdout)
    secret = re.search(r"secret: ([0-9a-f]{64})", completed.stdout)
    assert secret is not None
    again = run_json(workdir, "keys", "address", "--kind", "bitcoin", "--secret", secret.group(1))
    assert again["address"] in completed.stdout


# -- the API and dashboard, served for real ------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def served(workdir: pathlib.Path, evm_node: ReplayNode) -> Iterator[str]:
    config = str(write_config(workdir, ethereum=evm_node.url))
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "chainlab", "serve", "--port", str(port), "--config", config],
        cwd=workdir,
        env=_environment(workdir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        yield base
    finally:
        process.terminate()
        process.wait(timeout=10)


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url: str, *, method: str = "GET", headers: dict[str, str] | None = None) -> tuple[int, Any, Any]:
    request = urllib.request.Request(url, method=method, headers=headers or {}, data=b"" if method == "POST" else None)
    try:
        with OPENER.open(request, timeout=20) as response:
            body = response.read()
            status, response_headers = response.status, response.headers
    except urllib.error.HTTPError as error:
        body, status, response_headers = error.read(), error.code, error.headers
    try:
        return status, json.loads(body), response_headers
    except ValueError:
        return status, body.decode("utf-8", "replace"), response_headers


@pytest.mark.loopback
def test_the_dashboard_and_api_answer_on_loopback(served: str) -> None:
    status, page, headers = fetch(served + "/")
    assert status == 200 and "<title>chainlab" in page
    assert headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert fetch(served + "/static/app.js")[0] == 200
    status, payload, _ = fetch(served + "/api/chains/ethereum/status")
    assert status == 200 and payload["height"] == 2
    status, payload, _ = fetch(served + f"/api/chains/ethereum/balance?address={ANVIL_ACCOUNT}")
    assert status == 200 and payload["units"]["symbol"] == "ETH"
    status, payload, _ = fetch(served + "/api/index/ethereum?limit=2", method="POST")
    assert status == 200 and payload["blocks"] == 2


@pytest.mark.loopback
def test_the_api_refuses_rebinding_cross_site_posts_and_bad_numbers(served: str) -> None:
    assert fetch(served + "/api/version", headers={"Host": "evil.example"})[0] == 421
    status, _, _ = fetch(served + "/api/index/ethereum", method="POST", headers={"Origin": "https://evil.example"})
    assert status == 403
    status, payload, _ = fetch(served + f"/api/chains/ethereum/history?address={ANVIL_ACCOUNT}&limit=abc")
    assert status == 400 and "whole number" in payload["error"]["message"]
    status, payload, _ = fetch(served + "/api/chains/ethereum/block/-5")
    assert status == 400
    assert fetch(served + "/static/..%2f..%2fcli.py")[0] == 404


# -- the README, read as instructions --------------------------------------------


def _readme_commands() -> list[str]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    commands = []
    for block in re.findall(r"```bash\n(.*?)```", text, flags=re.S):
        for line in block.splitlines():
            line = line.split("  #")[0].strip()
            if line.startswith("chainlab "):
                commands.append(line)
    return commands


def test_the_readme_has_commands_to_check() -> None:
    assert len(_readme_commands()) >= 15


@pytest.mark.parametrize("command", _readme_commands())
def test_every_command_in_the_readme_parses(command: str) -> None:
    words = shlex.split(re.sub(r"<[^>]*>", "PLACEHOLDER", command))[1:]
    try:
        build_parser().parse_args(words)
    except SystemExit as exit_:  # argparse exits 0 for --help/--version, 2 for errors
        assert exit_.code == 0, f"the README shows `{command}`, which the CLI rejects"
