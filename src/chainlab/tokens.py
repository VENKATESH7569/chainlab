"""Token transfers, decoded from what the node actually returns.

One shape for every standard, so the indexer, the analysis queries and the API
do not each grow their own parser:

* **ERC-20**: ``Transfer(address,address,uint256)``, three topics, the amount in
  data.
* **ERC-721**: the same event signature, four topics, the token id in the fourth
  and no data. That is the whole difference, and it is why the topic count is
  the discriminator rather than a guess from the contract's name.
* **ERC-1155**: ``TransferSingle`` and ``TransferBatch``. A batch becomes one
  transfer per (id, amount) pair, in the order the contract emitted them.
* **SPL**: the ``spl-token`` program's parsed ``transfer`` and
  ``transferChecked`` instructions, which Solana's jsonParsed encoding hands
  over already decoded.

An ERC-721 whose contract does not index the token id looks exactly like an
ERC-20 transfer of 1. Nothing here can tell them apart, so the classifier says
ERC-20 and the token registry (which asks the contract) is the tie-breaker.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from chainlab.crypto.keccak import keccak_256

ERC20 = "erc20"
ERC721 = "erc721"
ERC1155 = "erc1155"
SPL_TOKEN = "spl-token"
SPL_NFT = "spl-nft"

STANDARDS = (ERC20, ERC721, ERC1155, SPL_TOKEN, SPL_NFT)

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
NATIVE = "native"


def _topic(signature: str) -> str:
    return "0x" + keccak_256(signature.encode("ascii")).hex()


TRANSFER = _topic("Transfer(address,address,uint256)")
TRANSFER_SINGLE = _topic("TransferSingle(address,address,address,uint256,uint256)")
TRANSFER_BATCH = _topic("TransferBatch(address,address,address,uint256[],uint256[])")

#: ERC-165 interface ids, for asking a contract what it is.
ERC165_ID = "0x01ffc9a7"
ERC721_ID = "0x80ac58cd"
ERC1155_ID = "0xd9b67a26"
ERC2981_ID = "0x2a55205a"


@dataclass(frozen=True)
class TokenTransfer:
    """One movement of one token. Amounts are exact integer strings."""

    standard: str
    token: str
    from_address: str | None
    to_address: str | None
    amount: str
    token_id: str | None = None
    sub_index: int = 0
    txid: str = ""
    log_index: int = 0

    @property
    def is_mint(self) -> bool:
        return self.from_address in (None, ZERO_ADDRESS)

    @property
    def is_burn(self) -> bool:
        return self.to_address in (None, ZERO_ADDRESS)

    def as_dict(self) -> dict[str, Any]:
        return {
            "standard": self.standard,
            "token": self.token,
            "from": self.from_address,
            "to": self.to_address,
            "amount": self.amount,
            "token_id": self.token_id,
            "txid": self.txid,
            "log_index": self.log_index,
            "sub_index": self.sub_index,
        }


def _word(raw: bytes, index: int) -> int:
    return int.from_bytes(raw[index * 32 : (index + 1) * 32], "big")


def _address(topic: str | None) -> str | None:
    if not topic:
        return None
    word = topic[2:] if topic.startswith("0x") else topic
    if len(word) < 40:
        return None
    return "0x" + word[-40:].lower()


def _uint_array(raw: bytes, offset: int) -> list[int] | None:
    """Read an ABI ``uint256[]`` at *offset*, or None if it runs past the data.

    The length word comes from whoever emitted the log. Trusting it would let a
    contract make the indexer invent rows (the padding reads as zeros) or loop
    for ever on a length of 2**255, so the whole array must be in the data.
    """
    if offset % 32 or offset + 32 > len(raw):
        return None
    length = _word(raw, offset // 32)
    if offset + 32 * (1 + length) > len(raw):
        return None
    return [_word(raw, offset // 32 + 1 + index) for index in range(length)]


def classify_log(
    *,
    txid: str,
    log_index: int,
    address: str,
    topics: Sequence[str],
    data: str,
) -> list[TokenTransfer]:
    """Decode one EVM log into zero or more transfers.

    Returns an empty list for anything that is not a transfer event, including
    logs from other standards: guessing would put made-up rows in the index.
    """
    if not topics:
        return []
    signature = topics[0].lower()
    try:
        raw = bytes.fromhex(data[2:]) if data and data.startswith("0x") else b""
    except ValueError:
        return []
    token = address.lower()

    if signature == TRANSFER:
        if len(topics) == 3:
            if len(raw) < 32:
                return []
            return [
                TokenTransfer(
                    standard=ERC20,
                    token=token,
                    from_address=_address(topics[1]),
                    to_address=_address(topics[2]),
                    amount=str(_word(raw, 0)),
                    txid=txid,
                    log_index=log_index,
                )
            ]
        if len(topics) >= 4:
            return [
                TokenTransfer(
                    standard=ERC721,
                    token=token,
                    from_address=_address(topics[1]),
                    to_address=_address(topics[2]),
                    amount="1",
                    token_id=str(int(topics[3], 16)),
                    txid=txid,
                    log_index=log_index,
                )
            ]
        return []

    if signature == TRANSFER_SINGLE and len(topics) >= 4 and len(raw) >= 64:
        return [
            TokenTransfer(
                standard=ERC1155,
                token=token,
                from_address=_address(topics[2]),
                to_address=_address(topics[3]),
                amount=str(_word(raw, 1)),
                token_id=str(_word(raw, 0)),
                txid=txid,
                log_index=log_index,
            )
        ]

    if signature == TRANSFER_BATCH and len(topics) >= 4 and len(raw) >= 64:
        ids_offset = _word(raw, 0)
        values_offset = _word(raw, 1)
        try:
            ids = _uint_array(raw, ids_offset)
            values = _uint_array(raw, values_offset)
        except (ValueError, IndexError):
            return []
        if ids is None or values is None or len(ids) != len(values):
            return []
        return [
            TokenTransfer(
                standard=ERC1155,
                token=token,
                from_address=_address(topics[2]),
                to_address=_address(topics[3]),
                amount=str(value),
                token_id=str(token_id),
                sub_index=position,
                txid=txid,
                log_index=log_index,
            )
            for position, (token_id, value) in enumerate(zip(ids, values, strict=True))
        ]

    return []


def standard_from_interface_ids(supported: dict[str, bool], *, decimals: int | None = None) -> str:
    """Turn ERC-165 answers into a standard name, with the honest fallback."""
    if supported.get(ERC1155_ID):
        return ERC1155
    if supported.get(ERC721_ID):
        return ERC721
    if decimals is not None:
        return ERC20
    return "unknown"


@dataclass(frozen=True)
class SplTransfer:
    """A parsed SPL token instruction, before the indexer stores it."""

    mint: str | None
    source: str | None
    destination: str | None
    authority: str | None
    amount: str
    instruction_index: int
    standard: str = SPL_TOKEN

    def as_transfer(self, *, txid: str, log_index: int = 0) -> TokenTransfer:
        return TokenTransfer(
            standard=self.standard,
            token=self.mint or "",
            from_address=self.source,
            to_address=self.destination,
            amount=self.amount,
            txid=txid,
            # The caller numbers every movement in the transaction, outer and
            # inner, in order. Adding the instruction's own position on top made
            # two different movements share an index and overwrite each other.
            log_index=log_index,
        )


def spl_transfers_from_instructions(
    instructions: Sequence[Any], *, inner: bool = False
) -> list[SplTransfer]:
    """Pull SPL token movements out of jsonParsed instructions.

    Handles the two transfer instructions the token program defines for moving
    value between accounts: ``transfer`` (amount only) and ``transferChecked``
    (amount plus the mint, which is what lets the index know which token moved).
    """
    found: list[SplTransfer] = []
    for position, instruction in enumerate(instructions or ()):
        if not isinstance(instruction, dict):
            continue
        program = str(instruction.get("program") or "")
        parsed = instruction.get("parsed")
        if not isinstance(parsed, dict) or not program.startswith("spl-token"):
            continue
        kind = parsed.get("type")
        info = parsed.get("info") or {}
        if kind == "transfer":
            found.append(
                SplTransfer(
                    mint=None,
                    source=info.get("source"),
                    destination=info.get("destination"),
                    authority=info.get("authority") or info.get("multisigAuthority"),
                    amount=str(info.get("amount", "0")),
                    instruction_index=position,
                )
            )
        elif kind == "transferChecked":
            token_amount = info.get("tokenAmount") or {}
            found.append(
                SplTransfer(
                    mint=info.get("mint"),
                    source=info.get("source"),
                    destination=info.get("destination"),
                    authority=info.get("authority") or info.get("multisigAuthority"),
                    amount=str(token_amount.get("amount", "0")),
                    instruction_index=position,
                )
            )
    return found


@dataclass
class TokenInfo:
    """What a contract or mint says about itself."""

    address: str
    standard: str
    symbol: str | None = None
    name: str | None = None
    decimals: int | None = None
    total_supply: str | None = None
    source: str = "node"
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "address": self.address,
            "standard": self.standard,
            "symbol": self.symbol,
            "name": self.name,
            "decimals": self.decimals,
            "total_supply": self.total_supply,
            "source": self.source,
        }
        if self.extra:
            payload["extra"] = dict(self.extra)
        return payload
