"""Deploy and call Solidity contracts on a local EVM devnet.

Compilation is not reimplemented here. Point this module at the artifact that
`forge build` or `solc --combined-json` produced, and it will encode the
constructor, sign the deployment with a development key, broadcast it to your
node, wait for the receipt and hand back the contract address.

The ABI codec covers the types a small contract uses: uint/int of any width,
address, bool, bytes32, bytes and string.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from chainlab.adapters.evm import EvmAdapter
from chainlab.crypto import rlp, secp256k1
from chainlab.crypto.keccak import keccak_256
from chainlab.errors import CapabilityError, ValidationError
from chainlab.tx.evm_tx import DynamicFeeTransaction, LegacyTransaction, address_to_bytes

GWEI = 10**9


def selector(signature: str) -> bytes:
    return keccak_256(signature.encode("ascii"))[:4]


def topic(signature: str) -> str:
    return "0x" + keccak_256(signature.encode("ascii")).hex()


def _pad(word: bytes) -> bytes:
    return word.rjust(32, b"\x00")


def _is_dynamic(type_name: str) -> bool:
    return type_name in {"string", "bytes"} or type_name.endswith("[]")


def _encode_static(type_name: str, value: Any) -> bytes:
    if type_name.startswith("uint"):
        bits = int(type_name[4:] or 256)
        number = int(value)
        if number < 0 or number >= 1 << bits:
            raise ValidationError(f"{number} does not fit in {type_name}")
        return _pad(number.to_bytes((bits + 7) // 8, "big"))
    if type_name.startswith("int"):
        bits = int(type_name[3:] or 256)
        number = int(value)
        limit = 1 << (bits - 1)
        if not -limit <= number < limit:
            raise ValidationError(f"{number} does not fit in {type_name}")
        return (number & ((1 << 256) - 1)).to_bytes(32, "big")
    if type_name == "address":
        raw = address_to_bytes(value)
        return _pad(raw)
    if type_name == "bool":
        return (1 if value else 0).to_bytes(32, "big")
    if type_name.startswith("bytes") and type_name[5:].isdigit():
        size = int(type_name[5:])
        raw = (
            value
            if isinstance(value, bytes)
            else bytes.fromhex(str(value)[2:] if str(value).startswith("0x") else str(value))
        )
        if len(raw) > size:
            raise ValidationError(f"{len(raw)} bytes do not fit in {type_name}")
        return raw.ljust(32, b"\x00")
    raise ValidationError(f"cannot encode ABI type {type_name}")


def encode_args(types: Sequence[str], values: Sequence[Any]) -> bytes:
    """ABI-encode a call's arguments: static words first, then each dynamic
    value as a length word followed by its data, with the offsets pointing at
    them. Strings and bytes are measured in bytes, arrays in items."""
    if len(types) != len(values):
        raise ValidationError(f"expected {len(types)} arguments, got {len(values)}")
    head: list[bytes] = []
    tail = b""
    head_size = 32 * len(types)
    for type_name, value in zip(types, values, strict=True):
        if not _is_dynamic(type_name):
            head.append(_encode_static(type_name, value))
            continue
        head.append((head_size + len(tail)).to_bytes(32, "big"))
        if type_name == "string":
            payload = str(value).encode("utf-8")
            tail += len(payload).to_bytes(32, "big") + payload.ljust(
                (len(payload) + 31) // 32 * 32, b"\x00"
            )
        elif type_name == "bytes":
            payload = value if isinstance(value, bytes) else bytes.fromhex(str(value))
            tail += len(payload).to_bytes(32, "big") + payload.ljust(
                (len(payload) + 31) // 32 * 32, b"\x00"
            )
        else:
            inner = type_name[:-2]
            if _is_dynamic(inner):
                raise ValidationError(f"nested arrays are not implemented: {type_name}")
            items = [_encode_static(inner, item) for item in value]
            tail += len(items).to_bytes(32, "big") + b"".join(items)
    return b"".join(head) + tail


def encode_call(signature: str, types: Sequence[str] = (), values: Sequence[Any] = ()) -> str:
    return "0x" + (selector(signature) + encode_args(types, values)).hex()


def _decode_at(type_name: str, raw: bytes, index: int) -> Any:
    word = raw[index * 32 : (index + 1) * 32]
    if len(word) < 32:
        raise ValidationError("return data is truncated")
    if type_name == "string":
        offset = int.from_bytes(word, "big")
        length = int.from_bytes(raw[offset : offset + 32], "big")
        return raw[offset + 32 : offset + 32 + length].decode("utf-8")
    if type_name == "bytes":
        offset = int.from_bytes(word, "big")
        length = int.from_bytes(raw[offset : offset + 32], "big")
        return raw[offset + 32 : offset + 32 + length]
    if type_name.endswith("[]"):
        inner = type_name[:-2]
        offset = int.from_bytes(word, "big")
        length = int.from_bytes(raw[offset : offset + 32], "big")
        return [_decode_at(inner, raw, offset // 32 + 1 + position) for position in range(length)]
    if type_name == "address":
        return secp256k1.to_checksum_address(word[12:])
    if type_name == "bool":
        return bool(int.from_bytes(word, "big"))
    if type_name.startswith("int"):
        value = int.from_bytes(word, "big")
        bits = int(type_name[3:] or 256)
        if value >= 1 << (bits - 1):
            value -= 1 << 256
        return value
    if type_name.startswith("uint"):
        return int.from_bytes(word, "big")
    if type_name.startswith("bytes"):
        size = int(type_name[5:])
        return word[:size]
    raise ValidationError(f"cannot decode ABI type {type_name}")


def decode(types: Sequence[str], data: str | bytes) -> list[Any]:
    """Decode return data.

    Arrays are read from their own offset, which is correct when an array is
    the last value returned, which is the only shape this project's calls use.
    """
    raw = bytes.fromhex(data[2:]) if isinstance(data, str) else data
    if len(raw) % 32 != 0 and len(raw) < 32:
        raise ValidationError("return data is shorter than one word")
    return [_decode_at(type_name, raw, index) for index, type_name in enumerate(types)]


@dataclass(frozen=True)
class ContractArtifact:
    abi: list[dict[str, Any]]
    bytecode: bytes

    @classmethod
    def load(cls, path: str | Path) -> ContractArtifact:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if "bytecode" in payload and isinstance(payload["bytecode"], dict):
            bytecode_hex = payload["bytecode"].get("object", "")
        elif "bytecode" in payload:
            bytecode_hex = payload["bytecode"]
        elif "evm" in payload:
            bytecode_hex = payload["evm"]["bytecode"]["object"]
        else:
            raise ValidationError(f"{path}: no bytecode in this artifact")
        abi = payload.get("abi") or []
        if not abi and "interface" in payload:
            abi = (
                json.loads(payload["interface"])
                if isinstance(payload["interface"], str)
                else payload["interface"]
            )
        return cls(
            abi=abi,
            bytecode=bytes.fromhex(bytecode_hex[2:] if bytecode_hex.startswith("0x") else bytecode_hex),
        )

    def function(self, name: str) -> dict[str, Any]:
        for entry in self.abi:
            if entry.get("type", "function") == "function" and entry.get("name") == name:
                return entry
        raise ValidationError(f"the ABI has no function named {name}")

    def constructor_types(self) -> list[str]:
        for entry in self.abi:
            if entry.get("type") == "constructor":
                return [item["type"] for item in entry.get("inputs", [])]
        return []


def contract_address(sender: bytes, nonce: int) -> str:
    return secp256k1.to_checksum_address(keccak_256(rlp.encode([sender, nonce]))[-20:])


def _fees(adapter: EvmAdapter) -> tuple[int, int]:
    """(max_priority_fee, max_fee) from the node's own base fee."""
    latest = adapter.client.call("eth_getBlockByNumber", "latest", False) or {}
    base_fee = int(latest.get("baseFeePerGas", "0x0"), 16)
    priority = GWEI
    if base_fee:
        return priority, base_fee * 2 + priority
    price = adapter.gas_price()
    return 0, price or GWEI


def _send_transaction(
    adapter: EvmAdapter,
    private_key: int,
    *,
    to: bytes,
    data: bytes,
    value: int = 0,
    gas: int | None = None,
    wait: bool = True,
    timeout: float = 60.0,
    eip1559: bool = True,
) -> dict[str, Any]:
    sender = secp256k1.public_key_to_address(secp256k1.private_key_to_public(private_key))
    nonce = adapter.get_nonce(secp256k1.to_checksum_address(sender))
    estimate = gas or adapter.estimate_gas(
        {
            "from": secp256k1.to_checksum_address(sender),
            "to": secp256k1.to_checksum_address(to) if to else None,
            "data": "0x" + data.hex(),
            "value": hex(value),
        }
    )
    gas_limit = int(estimate * 1.2) + 5000
    chain_id = adapter.chain_id()
    if eip1559:
        priority, max_fee = _fees(adapter)
        tx: DynamicFeeTransaction | LegacyTransaction = DynamicFeeTransaction(
            chain_id=chain_id,
            nonce=nonce,
            max_priority_fee_per_gas=priority,
            max_fee_per_gas=max_fee,
            gas=gas_limit,
            to=to,
            value=value,
            data=data,
        )
    else:
        tx = LegacyTransaction(
            nonce=nonce,
            gas_price=adapter.gas_price(),
            gas=gas_limit,
            to=to,
            value=value,
            data=data,
            chain_id=chain_id,
        )
    raw = tx.sign(private_key)
    txid = adapter.broadcast_transaction(raw)
    result: dict[str, Any] = {"txid": txid, "nonce": nonce, "gas": gas_limit}
    if wait:
        receipt = wait_for_receipt(adapter, txid, timeout=timeout)
        result["receipt"] = receipt
        result["status"] = "confirmed" if int(receipt.get("status", "0x0"), 16) == 1 else "failed"
        result["contract_address"] = contract_address(sender, nonce) if not to else None
    return result


def wait_for_receipt(
    adapter: EvmAdapter, txid: str, timeout: float = 60.0, interval: float = 0.5
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        receipt = adapter.client.call("eth_getTransactionReceipt", txid)
        if receipt:
            return receipt
        time.sleep(interval)
    raise CapabilityError(f"no receipt for {txid} after {timeout:.0f}s; is the devnet mining?")


def deploy(
    adapter: EvmAdapter,
    private_key: int,
    artifact: ContractArtifact,
    args: Sequence[Any] = (),
    *,
    value: int = 0,
    wait: bool = True,
    timeout: float = 60.0,
) -> dict[str, Any]:
    types = artifact.constructor_types()
    data = artifact.bytecode + encode_args(types, args)
    return _send_transaction(adapter, private_key, to=b"", data=data, value=value, wait=wait, timeout=timeout)


def call(
    adapter: EvmAdapter,
    address: str,
    signature: str,
    types: Sequence[str] = (),
    values: Sequence[Any] = (),
    *,
    returns: str | Sequence[str] = "uint256",
    sender: str | None = None,
) -> Any:
    """Read-only call. *signature* is the Solidity signature without returns.

    Pass a list of types for a function that returns several values, and the
    answer is a tuple in the order the ABI lists them.
    """
    data = encode_call(signature.split(" returns")[0].strip(), types, values)
    result = adapter.call_readonly(address, data, sender=sender)
    if isinstance(returns, str):
        return decode([returns], result.output)[0]
    return tuple(decode(list(returns), result.output))


def send(
    adapter: EvmAdapter,
    private_key: int,
    address: str,
    signature: str,
    types: Sequence[str] = (),
    values: Sequence[Any] = (),
    *,
    value: int = 0,
    wait: bool = True,
    timeout: float = 60.0,
) -> dict[str, Any]:
    call_signature = signature.split(" returns")[0].strip()
    data = bytes.fromhex(encode_call(call_signature, types, values)[2:])
    return _send_transaction(
        adapter,
        private_key,
        to=address_to_bytes(address),
        data=data,
        value=value,
        wait=wait,
        timeout=timeout,
    )


def build_with_forge(project_dir: str | Path, *, forge: str = "forge") -> dict[str, Any]:
    """Compile a Foundry project by calling `forge build`.

    chainlab does not compile Solidity itself: solc is a large compiler with its
    own release cadence, and Foundry is the free tool that already wraps it.
    This runs the compiler you installed, and says so plainly when it is missing.
    """
    import shutil
    import subprocess

    if shutil.which(forge) is None:
        raise CapabilityError(
            f"{forge!r} is not on PATH. Install Foundry (free software) or compile "
            "with solc and load the artifact with ContractArtifact.load."
        )
    project = Path(project_dir).expanduser()
    if not project.is_dir():
        raise ValidationError(f"{project} is not a directory")
    completed = subprocess.run(
        [forge, "build", "--root", str(project)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise CapabilityError(f"forge build failed in {project}: {completed.stderr.strip()[:400]}")
    artifacts = sorted(str(path.relative_to(project)) for path in project.glob("out/**/*.json"))
    return {
        "project": str(project),
        "command": f"{forge} build --root {project}",
        "artifacts": artifacts,
        "stdout": completed.stdout.strip()[-400:],
    }


def events(
    adapter: EvmAdapter,
    address: str,
    event_signature: str,
    *,
    from_height: int = 0,
    to_height: int | str = "latest",
) -> list[dict[str, Any]]:
    logs = adapter.get_logs(
        address=address,
        from_height=from_height,
        to_height=to_height,
        topics=[topic(event_signature)],
    )
    return [
        {
            "txid": log.txid,
            "log_index": log.log_index,
            "topics": list(log.topics),
            "data": log.data,
            "decoded": _decode_event(event_signature, log.topics, log.data),
        }
        for log in logs
    ]


def _decode_event(signature: str, topics: Sequence[str], data: str) -> dict[str, Any]:
    """Decode indexed words into addresses/values for a simple event."""
    decoded: dict[str, Any] = {}
    for position, item in enumerate(topics[1:], start=1):
        word = bytes.fromhex(item[2:])
        decoded[f"topic{position}"] = secp256k1.to_checksum_address(word[12:])
    if data and data != "0x":
        words = bytes.fromhex(data[2:])
        for index in range(len(words) // 32):
            decoded[f"data{index}"] = int.from_bytes(words[index * 32 : (index + 1) * 32], "big")
    return decoded
