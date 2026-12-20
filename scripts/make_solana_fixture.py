"""Build the Solana fixture used by the offline tests.

Unlike the Ethereum and Bitcoin fixtures, this one was NOT captured from a
running node: no validator would fit on the machine this project was built on
(1 GB of RAM). It is written from the documented JSON-RPC response shapes, and
the account keys, signatures and slot numbers are synthetic. The adapter tests
therefore prove that chainlab parses and normalises those shapes correctly;
they do not prove that a real validator returns byte-identical payloads.

Everything that could be cross-checked without a node was: the message and the
signature bytes in this fixture match `solders` exactly (see
scripts/crosscheck_solana.py and `chainlab selftest`).
"""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab.crypto import base58, ed25519
from chainlab.tx import sol_tx

PAYER_SEED = bytes(range(32))
PAYER = ed25519.public_key(PAYER_SEED)
RECIPIENT = bytes([0x22]) * 32
BLOCKHASH = bytes([0x11]) * 32
SLOT = 40
SIGNATURE = base58.encode(ed25519.sign(PAYER_SEED, b"chainlab fixture transaction"))
PAYER_ADDRESS = sol_tx.address_of(PAYER)
RECIPIENT_ADDRESS = sol_tx.address_of(RECIPIENT)
PROGRAM = "11111111111111111111111111111111"


def transaction_payload() -> dict:
    return {
        "slot": SLOT,
        "blockTime": 1766000000,
        "version": "legacy",
        "meta": {
            "err": None,
            "status": {"Ok": None},
            "fee": 5000,
            "preBalances": [5_000_000_000, 0, 1],
            "postBalances": [4_998_995_000, 1_000_000, 1],
            "preTokenBalances": [],
            "postTokenBalances": [],
            "logMessages": [
                "Program 11111111111111111111111111111111 invoke [1]",
                "Program 11111111111111111111111111111111 success",
            ],
            "innerInstructions": [],
            "rewards": [],
            "loadedAddresses": {"writable": [], "readonly": []},
            "computeUnitsConsumed": 150,
        },
        "transaction": {
            "signatures": [SIGNATURE],
            "message": {
                "accountKeys": [
                    {
                        "pubkey": PAYER_ADDRESS,
                        "signer": True,
                        "writable": True,
                        "source": "transaction",
                    },
                    {
                        "pubkey": RECIPIENT_ADDRESS,
                        "signer": False,
                        "writable": True,
                        "source": "transaction",
                    },
                    {
                        "pubkey": PROGRAM,
                        "signer": False,
                        "writable": False,
                        "source": "transaction",
                    },
                ],
                "recentBlockhash": sol_tx.address_of(BLOCKHASH),
                "instructions": [
                    {
                        "program": "system",
                        "programId": PROGRAM,
                        "stackHeight": None,
                        "parsed": {
                            "type": "transfer",
                            "info": {
                                "source": PAYER_ADDRESS,
                                "destination": RECIPIENT_ADDRESS,
                                "lamports": 1_000_000,
                            },
                        },
                    }
                ],
            },
        },
    }


def build() -> dict:
    payload = transaction_payload()
    block = {
        "blockhash": sol_tx.address_of(BLOCKHASH),
        "previousBlockhash": sol_tx.address_of(bytes([0x10]) * 32),
        "parentSlot": SLOT - 1,
        "blockTime": 1766000000,
        "blockHeight": SLOT,
        "transactions": [payload],
        "rewards": [],
    }
    signatures_block = {
        "blockhash": block["blockhash"],
        "previousBlockhash": block["previousBlockhash"],
        "parentSlot": SLOT - 1,
        "blockTime": block["blockTime"],
        "blockHeight": SLOT,
        "signatures": [SIGNATURE],
    }
    return {
        "note": (
            "Written from the documented Solana JSON-RPC shapes, not captured from a "
            "validator: the machine had 1 GB of RAM. Account keys, signatures and slot "
            "numbers are synthetic; message and signature bytes match solders."
        ),
        "calls": [
            {
                "method": "getVersion",
                "params": [],
                "result": {"solana-core": "2.1.13", "feature-set": 1234},
            },
            {"method": "getSlot", "params": [], "result": SLOT},
            {"method": "getBlockHeight", "params": [], "result": SLOT},
            {
                "method": "getBalance",
                "params": [PAYER_ADDRESS],
                "result": {"context": {"slot": SLOT}, "value": 4_998_995_000},
            },
            {
                "method": "getSignaturesForAddress",
                "params": [PAYER_ADDRESS, {"limit": 10}],
                "result": [
                    {
                        "signature": SIGNATURE,
                        "slot": SLOT,
                        "err": None,
                        "memo": None,
                        "blockTime": 1766000000,
                    }
                ],
            },
            {
                "method": "getTransaction",
                "params": [
                    SIGNATURE,
                    {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0},
                ],
                "result": payload,
            },
            {
                "method": "getBlock",
                "params": [
                    SLOT,
                    {
                        "encoding": "json",
                        "transactionDetails": "signatures",
                        "rewards": False,
                        "maxSupportedTransactionVersion": 0,
                    },
                ],
                "result": signatures_block,
            },
            {
                "method": "getBlock",
                "params": [
                    SLOT,
                    {
                        "encoding": "jsonParsed",
                        "transactionDetails": "full",
                        "rewards": False,
                        "maxSupportedTransactionVersion": 0,
                    },
                ],
                "result": block,
            },
            {
                "method": "getAccountInfo",
                "params": [RECIPIENT_ADDRESS, {"encoding": "base64"}],
                "result": {
                    "context": {"slot": SLOT},
                    "value": {
                        "lamports": 1_000_000,
                        "owner": PROGRAM,
                        "data": ["", "base64"],
                        "executable": False,
                        "rentEpoch": 0,
                        "space": 0,
                    },
                },
            },
            {
                "method": "getTokenAccountsByOwner",
                "params": [
                    PAYER_ADDRESS,
                    {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
                    {"encoding": "jsonParsed"},
                ],
                "result": {"context": {"slot": SLOT}, "value": []},
            },
            {
                "method": "simulateTransaction",
                "params": [
                    "AA==",
                    {
                        "encoding": "base64",
                        "sigVerify": False,
                        "replaceRecentBlockhash": True,
                        "commitment": "processed",
                    },
                ],
                "result": {
                    "context": {"slot": SLOT},
                    "value": {
                        "err": None,
                        "logs": ["Program log: hello from a program"],
                        "unitsConsumed": 120,
                        "returnData": {"programId": PROGRAM, "data": ["AQ==", "base64"]},
                    },
                },
            },
        ],
    }


if __name__ == "__main__":
    target = ROOT / "tests" / "fixtures" / "solana" / "localnet.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")
    print(f"wrote {target}")
