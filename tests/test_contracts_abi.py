"""The small ABI codec used to deploy and call EVM contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from chainlab.contracts import evm as contracts
from chainlab.errors import ValidationError

ARTIFACT = Path(__file__).parent / "fixtures" / "ethereum" / "Counter.json"


def test_selector_matches_the_well_known_transfer() -> None:
    assert contracts.selector("transfer(address,uint256)").hex() == "a9059cbb"


def test_event_topic_matches_erc20_transfer() -> None:
    assert contracts.topic("Transfer(address,address,uint256)") == (
        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
    )


def test_encode_call_layout() -> None:
    encoded = contracts.encode_call("setCount(uint256)", ["uint256"], [99])
    assert encoded.startswith("0x")
    assert encoded[2:10] == contracts.selector("setCount(uint256)").hex()
    assert encoded.endswith("63")


def test_encode_static_and_dynamic_arguments() -> None:
    data = contracts.encode_args(["address", "uint256", "string"], ["0x" + "11" * 20, 5, "hello"])
    assert len(data) % 32 == 0
    assert data[-32:].startswith(b"hello".ljust(32, b"\x00"))


def test_argument_count_is_checked() -> None:
    with pytest.raises(ValidationError):
        contracts.encode_args(["uint256"], [])


def test_uint_range_is_checked() -> None:
    with pytest.raises(ValidationError):
        contracts.encode_args(["uint8"], [256])
    with pytest.raises(ValidationError):
        contracts.encode_args(["uint256"], [-1])


def test_decode_scalars() -> None:
    assert contracts.decode(["uint256"], "0x" + (7).to_bytes(32, "big").hex()) == [7]
    assert contracts.decode(["bool"], "0x" + (1).to_bytes(32, "big").hex()) == [True]
    address_word = bytes(12) + bytes.fromhex("11" * 20)
    assert contracts.decode(["address"], "0x" + address_word.hex())[0].startswith("0x1111")


def test_decode_string() -> None:
    payload = b"hello"
    data = (32).to_bytes(32, "big") + len(payload).to_bytes(32, "big") + payload.ljust(32, b"\x00")
    assert contracts.decode(["string"], "0x" + data.hex()) == ["hello"]


def test_decode_signed_integer() -> None:
    negative = (-5) & ((1 << 256) - 1)
    assert contracts.decode(["int256"], "0x" + negative.to_bytes(32, "big").hex()) == [-5]


def test_artifact_loads_bytecode_and_abi() -> None:
    artifact = contracts.ContractArtifact.load(ARTIFACT)
    assert artifact.bytecode.startswith(b"\x60")
    assert artifact.constructor_types() == ["uint256"]
    assert artifact.function("count")["outputs"][0]["type"] == "uint256"


def test_artifact_rejects_unknown_function() -> None:
    artifact = contracts.ContractArtifact.load(ARTIFACT)
    with pytest.raises(ValidationError):
        artifact.function("nope")


def test_contract_address_vector() -> None:
    sender = bytes.fromhex("f39Fd6e51aad88F6F4ce6aB8827279cffFb92266")
    assert contracts.contract_address(sender, 0) == "0x5FbDB2315678afecb367f032d93F642f64180aa3"


def test_call_returns_a_single_decoded_value() -> None:
    class FakeAdapter:
        def call_readonly(self, target, data="", **kwargs):
            class Result:
                output = "0x" + (11).to_bytes(32, "big").hex()

            return Result()

    assert contracts.call(FakeAdapter(), "0x" + "11" * 20, "count()") == 11


def test_event_decoding_reads_topics_and_data() -> None:
    topics = [contracts.topic("Incremented(address,uint256)"), "0x" + "00" * 12 + "11" * 20]
    data = "0x" + (8).to_bytes(32, "big").hex()
    decoded = contracts._decode_event("Incremented(address,uint256)", topics, data)
    assert decoded["topic1"].startswith("0x1111")
    assert decoded["data0"] == 8


class DeployableAdapter:
    """Enough of an adapter to exercise deploy/send without a node."""

    def __init__(self) -> None:
        self.broadcast: list[str] = []
        self.client = self
        self.nonce = 0

    def get_nonce(self, address: str) -> int:
        self.nonce += 1
        return self.nonce - 1

    def chain_id(self) -> int:
        return 31337

    def gas_price(self) -> int:
        return 10**9

    def estimate_gas(self, call: dict) -> int:
        return 100_000

    def call(self, method: str, *params):
        if method == "eth_getBlockByNumber":
            return {"baseFeePerGas": hex(10**9)}
        if method == "eth_getTransactionReceipt":
            return {"status": "0x1", "gasUsed": "0x5208", "effectiveGasPrice": hex(10**9)}
        raise AssertionError(f"unexpected call {method}")

    def broadcast_transaction(self, raw) -> str:
        self.broadcast.append(raw.hex() if isinstance(raw, bytes) else raw)
        return "0x" + "ab" * 32


def test_deploy_builds_and_broadcasts_a_contract_creation() -> None:
    adapter = DeployableAdapter()
    artifact = contracts.ContractArtifact.load(ARTIFACT)
    result = contracts.deploy(adapter, int("11" * 32, 16), artifact, args=[5])
    assert result["status"] == "confirmed"
    assert result["contract_address"].startswith("0x")
    assert adapter.broadcast and adapter.broadcast[0].startswith("02")  # a type-2 transaction


def test_send_calls_the_contract_with_encoded_data() -> None:
    adapter = DeployableAdapter()
    result = contracts.send(
        adapter, int("11" * 32, 16), "0x" + "22" * 20, "setCount(uint256)", ["uint256"], [7]
    )
    assert result["status"] == "confirmed"
    assert result["contract_address"] is None


def test_wait_for_receipt_times_out() -> None:
    class Never(DeployableAdapter):
        def call(self, method: str, *params):
            return None

    from chainlab.errors import CapabilityError

    with pytest.raises(CapabilityError):
        contracts.wait_for_receipt(Never(), "0xdead", timeout=0.01)


def test_events_helper_decodes(monkeypatch: pytest.MonkeyPatch) -> None:
    class WithLogs:
        def get_logs(self, **kwargs):
            class Log:
                txid = "0xabc"
                log_index = 0
                topics = (contracts.topic("Incremented(address,uint256)"), "0x" + "00" * 12 + "11" * 20)
                data = "0x" + (9).to_bytes(32, "big").hex()

            return [Log()]

    result = contracts.events(WithLogs(), "0x" + "22" * 20, "Incremented(address,uint256)")
    assert result[0]["decoded"]["data0"] == 9


def test_build_with_forge_reports_a_missing_compiler(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from chainlab.errors import CapabilityError

    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(CapabilityError) as error:
        contracts.build_with_forge(tmp_path)
    assert "not on PATH" in str(error.value)


def test_build_with_forge_runs_the_compiler(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "Counter.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/forge")

    class Completed:
        returncode = 0
        stdout = "compiled"
        stderr = ""

    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return Completed()

    monkeypatch.setattr("subprocess.run", fake_run)
    result = contracts.build_with_forge(tmp_path)
    assert calls[0][:2] == ["forge", "build"]
    assert result["artifacts"] == ["out/Counter.json"]


def test_build_with_forge_reports_a_failed_build(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from chainlab.errors import CapabilityError

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/forge")

    class Failed:
        returncode = 1
        stdout = ""
        stderr = "Error: solc not found"

    monkeypatch.setattr("subprocess.run", lambda argv, **kwargs: Failed())
    with pytest.raises(CapabilityError) as error:
        contracts.build_with_forge(tmp_path)
    assert "forge build failed" in str(error.value)


def test_build_with_forge_rejects_a_missing_directory(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from chainlab.errors import ValidationError

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/forge")
    with pytest.raises(ValidationError):
        contracts.build_with_forge(tmp_path / "nope")


def test_static_arrays_encode_the_way_solc_does() -> None:
    # Cross-checked against `cast calldata "mintBatch(address,uint256[],uint256[])"`
    # on the anvil devnet, which is the authority for ABI encoding.
    encoded = contracts.encode_call(
        "mintBatch(address,uint256[],uint256[])",
        ["address", "uint256[]", "uint256[]"],
        ["0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266", [1, 2, 3], [10, 20, 30]],
    )
    assert encoded == (
        "0xd81d0a15"
        "000000000000000000000000f39fd6e51aad88f6f4ce6ab8827279cfffb92266"
        "0000000000000000000000000000000000000000000000000000000000000060"
        "00000000000000000000000000000000000000000000000000000000000000e0"
        "0000000000000000000000000000000000000000000000000000000000000003"
        "0000000000000000000000000000000000000000000000000000000000000001"
        "0000000000000000000000000000000000000000000000000000000000000002"
        "0000000000000000000000000000000000000000000000000000000000000003"
        "0000000000000000000000000000000000000000000000000000000000000003"
        "000000000000000000000000000000000000000000000000000000000000000a"
        "0000000000000000000000000000000000000000000000000000000000000014"
        "000000000000000000000000000000000000000000000000000000000000001e"
    )


def test_an_array_length_is_counted_in_items_not_bytes() -> None:
    encoded = contracts.encode_call("f(uint256[])", ["uint256[]"], [[7, 8]])
    payload = bytes.fromhex(encoded[10:])
    assert int.from_bytes(payload[32:64], "big") == 2  # the length word
    assert int.from_bytes(payload[64:96], "big") == 7


def test_arrays_decode_and_a_tuple_comes_back_in_order() -> None:
    data = (
        "0x"
        "000000000000000000000000f39fd6e51aad88f6f4ce6ab8827279cfffb92266"
        "0000000000000000000000000000000000000000000000000000000000000040"
        "0000000000000000000000000000000000000000000000000000000000000002"
        "0000000000000000000000000000000000000000000000000000000000000005"
        "0000000000000000000000000000000000000000000000000000000000000006"
    )
    receiver, amounts = contracts.decode(["address", "uint256[]"], data)
    assert receiver == "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
    assert amounts == [5, 6]
