"""Cross-check chainlab's Solana encoding against solders, byte for byte.

solders is the reference implementation used by solana-py. It is NOT a
dependency of chainlab; this script exists so the claim "our bytes match the
reference" can be re-checked by anyone, and it is what produced the constants
in `chainlab selftest`.

    pip install solders
    python scripts/crosscheck_solana.py
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab.crypto import ed25519
from chainlab.tx import sol_tx


def main() -> int:
    try:
        from solders.hash import Hash
        from solders.keypair import Keypair
        from solders.message import Message as SoldersMessage
        from solders.pubkey import Pubkey
        from solders.system_program import TransferParams, transfer
        from solders.transaction import Transaction as SoldersTransaction
    except ImportError:
        print("solders is not installed: pip install solders")
        return 2

    seed = bytes(range(32))
    destination = bytes.fromhex("22" * 32)
    blockhash = bytes.fromhex("11" * 32)

    instruction = sol_tx.transfer_instruction(ed25519.public_key(seed), destination, 1_000_000)
    message = sol_tx.compile_message(ed25519.public_key(seed), [instruction], blockhash)
    transaction = sol_tx.sign_message(message, [seed])

    keypair = Keypair.from_seed(seed)
    reference_instruction = transfer(
        TransferParams(
            from_pubkey=keypair.pubkey(),
            to_pubkey=Pubkey.from_bytes(destination),
            lamports=1_000_000,
        )
    )
    reference_message = SoldersMessage.new_with_blockhash(
        [reference_instruction], keypair.pubkey(), Hash.from_bytes(blockhash)
    )
    reference_transaction = SoldersTransaction.new_unsigned(reference_message)
    reference_transaction.sign([keypair], Hash.from_bytes(blockhash))

    checks = {
        "public key": ed25519.public_key(seed) == bytes(keypair.pubkey()),
        "compiled message": message.serialize() == bytes(reference_message),
        "signature": transaction.signatures[0] == bytes(reference_transaction.signatures[0]),
        "full transaction": transaction.serialize() == bytes(reference_transaction),
    }
    for name, ok in checks.items():
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
