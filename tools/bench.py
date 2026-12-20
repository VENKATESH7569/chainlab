"""Time chainlab's pure-Python primitives, and write docs/assets/bench.json.

Everything chainlab signs or hashes is done in this repository's own Python
(no C extension, no dependency), which is what keeps it auditable and also
what makes it slow next to libsecp256k1. This script measures how slow, so
the README can say it with numbers instead of adjectives.

    python tools/bench.py            # measure and write docs/assets/bench.json
    python tools/bench.py --quick    # one short pass, print only

The numbers depend on the machine; the file records which one.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab import __version__  # noqa: E402
from chainlab.contracts import evm as contracts  # noqa: E402
from chainlab.crypto import bech32, ed25519, rlp, secp256k1  # noqa: E402
from chainlab.crypto.keccak import keccak_256  # noqa: E402
from chainlab.tx import sol_tx  # noqa: E402
from chainlab.tx.evm_tx import DynamicFeeTransaction, address_to_bytes  # noqa: E402

OUT = ROOT / "docs" / "assets" / "bench.json"

# Published development keys (anvil account 0, RFC 8032 test 1): never funded.
EVM_KEY = int("ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80", 16)
ED_SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")


def operations() -> Iterator[tuple[str, str, Callable[[], object]]]:
    digest = keccak_256(b"chainlab")
    signature = secp256k1.sign(EVM_KEY, digest)
    public_point = secp256k1.point_mul(EVM_KEY)
    message = b"chainlab" * 8
    ed_public = ed25519.public_key(ED_SEED)
    ed_signature = ed25519.sign(ED_SEED, message)
    kib = bytes(range(256)) * 4
    tx = DynamicFeeTransaction(
        chain_id=31337,
        nonce=0,
        max_priority_fee_per_gas=10**9,
        max_fee_per_gas=3 * 10**9,
        gas=21000,
        to=address_to_bytes("0x" + "22" * 20),
        value=1,
    )
    payer = ed_public
    transfer = sol_tx.transfer_instruction(payer, bytes([2]) * 32, 5000)

    yield "hash", "keccak-256 of 1 KiB", lambda: keccak_256(kib)
    yield "encode", "RLP encode a 9-field list", lambda: rlp.encode([b"\x01" * 32] * 9)
    yield "encode", "ABI encode (address, uint256[3], string)", lambda: contracts.encode_args(
        ["address", "uint256[3]", "string"], ["0x" + "11" * 20, [1, 2, 3], "hello"]
    )
    yield "encode", "bech32 P2WPKH address", lambda: bech32.encode_segwit("bc", 0, b"\x11" * 20)
    yield "sign", "secp256k1 sign (RFC 6979)", lambda: secp256k1.sign(EVM_KEY, digest)
    yield "sign", "secp256k1 verify", lambda: secp256k1.verify(public_point, digest, signature.r, signature.s)
    yield "sign", "ed25519 sign", lambda: ed25519.sign(ED_SEED, message)
    yield "sign", "ed25519 verify", lambda: ed25519.verify(ed_public, message, ed_signature)
    yield "transaction", "EIP-1559 transfer, signed", lambda: tx.sign(EVM_KEY)
    yield "transaction", "Solana transfer, compiled and signed", lambda: sol_tx.sign_message(
        sol_tx.compile_message(payer, [transfer], bytes(32)), [ED_SEED]
    )


def _time(func: Callable[[], object], repeats: int, min_ns: int) -> float:
    """Median microseconds per call over *repeats* runs of at least *min_ns* each."""
    loops = 1
    while True:
        start = time.perf_counter_ns()
        for _ in range(loops):
            func()
        if time.perf_counter_ns() - start >= min_ns or loops >= 1 << 20:
            break
        loops *= 2
    samples = []
    for _ in range(repeats):
        start = time.perf_counter_ns()
        for _ in range(loops):
            func()
        samples.append((time.perf_counter_ns() - start) / loops / 1000)
    return statistics.median(samples)


def _processor() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass  # no /proc on macOS or Windows: fall back to what platform reports
    return platform.processor() or "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="one short pass; do not write")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    repeats, min_ns = (1, 1_000_000) if args.quick else (7, 200_000_000)

    rows = []
    for group, label, func in operations():
        micros = _time(func, repeats, min_ns)
        rows.append({"group": group, "operation": label, "median_us": round(micros, 2)})
        print(f"{group:12} {label:44} {micros:12.2f} us")

    if args.quick:
        return 0
    result = {
        "note": "Median microseconds per call, from tools/bench.py. Pure Python, no C extensions.",
        "chainlab_version": __version__,
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "platform": f"{platform.system()} {platform.machine()}",
        "processor": _processor(),
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "repeats": repeats,
        "results": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
