"""Chain registry.

Each entry names a chain, the kind of node software behind it and the local
endpoint chainlab talks to by default. The defaults are development chains:
anvil/geth dev mode for EVM, bitcoind regtest, solana-test-validator. Mainnet
endpoints are deliberately absent; you add your own in a config file.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from chainlab.errors import ConfigError

EVM = "evm"
BITCOIN = "bitcoin"
SOLANA = "solana"
COSMOS = "cosmos"

#: Every kind of node software this project can talk to.
KINDS = (EVM, BITCOIN, SOLANA, COSMOS)


@dataclass(frozen=True)
class ChainSpec:
    key: str
    kind: str
    name: str
    symbol: str
    network: str
    default_endpoint: str
    decimals: int
    chain_id: int | None = None
    finality_depth: int = 0
    notes: str = ""
    #: Base58 version bytes for a Bitcoin-family chain, keyed p2pkh / p2sh
    #: (and p2sh2 where a chain has two, like Litecoin's legacy '3' addresses).
    address_versions: dict[str, int] = field(default_factory=dict)
    #: bech32 human-readable part ("bc", "ltc", "bcrt"), empty when the chain
    #: has no segwit addresses at all, which is the case for Dogecoin.
    bech32_hrp: str = ""
    #: The chain's own denom for a Cosmos chain, e.g. "uatom"; balances in other
    #: denoms are reported separately rather than added together.
    denom: str = ""

    @property
    def is_evm(self) -> bool:
        return self.kind == EVM

    @classmethod
    def from_mapping(cls, entry: Mapping[str, Any]) -> ChainSpec:
        """Build a spec from one config entry.

        This is the whole of "adding a chain": a dict with a kind, a symbol and
        an endpoint you run. Nothing in the code names the chain, which is what
        makes Polygon, Arbitrum, Base, Optimism or your own fork a config change
        rather than a patch.
        """
        missing = [
            field
            for field in ("key", "kind", "name", "symbol", "network", "decimals", "default_endpoint")
            if entry.get(field) in (None, "")
        ]
        if missing:
            raise ConfigError(f"chain entry is missing {', '.join(missing)}: {dict(entry)!r}")
        kind = str(entry["kind"])
        if kind not in KINDS:
            raise ConfigError(f"chain {entry['key']!r} has kind {kind!r}; known kinds: {', '.join(KINDS)}")
        chain_id = entry.get("chain_id")
        if chain_id is not None and not isinstance(chain_id, int):
            raise ConfigError(f"chain {entry['key']!r}: chain_id must be an integer")
        versions = entry.get("address_versions") or {}
        if not isinstance(versions, Mapping):
            raise ConfigError(f"chain {entry['key']!r}: address_versions must be an object")
        try:
            address_versions = {str(name): int(value) for name, value in versions.items()}
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"chain {entry['key']!r}: address_versions values must be integers"
            ) from exc
        if kind == BITCOIN and not address_versions:
            raise ConfigError(
                f"chain {entry['key']!r} is kind bitcoin but declares no address_versions; "
                "p2pkh and p2sh version bytes are what make its addresses decodable"
            )
        try:
            decimals = int(entry["decimals"])
            finality_depth = int(entry.get("finality_depth", 0))
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"chain {entry['key']!r}: decimals and finality_depth must be integers"
            ) from exc
        return cls(
            key=str(entry["key"]),
            kind=kind,
            name=str(entry["name"]),
            symbol=str(entry["symbol"]),
            network=str(entry["network"]),
            default_endpoint=str(entry["default_endpoint"]),
            decimals=decimals,
            chain_id=chain_id,
            finality_depth=finality_depth,
            notes=str(entry.get("notes", "")),
            address_versions=address_versions,
            bech32_hrp=str(entry.get("bech32_hrp", "")),
            denom=str(entry.get("denom", "")),
        )

    @property
    def address_params(self) -> dict[str, Any]:
        """The Bitcoin-family parameters, in the shape the script codec wants."""
        return {
            "p2pkh": self.address_versions.get("p2pkh"),
            "p2sh": self.address_versions.get("p2sh"),
            "p2sh2": self.address_versions.get("p2sh2"),
            "hrp": self.bech32_hrp,
        }


CHAIN_SPECS: dict[str, ChainSpec] = {
    "ethereum": ChainSpec(
        key="ethereum",
        kind=EVM,
        name="Ethereum",
        symbol="ETH",
        network="devnet",
        default_endpoint="http://127.0.0.1:8545",
        decimals=18,
        chain_id=31337,
        finality_depth=0,
        notes="anvil or geth --dev by default; point at your own node for mainnet",
    ),
    "bnb": ChainSpec(
        key="bnb",
        kind=EVM,
        name="BNB Smart Chain",
        symbol="BNB",
        network="devnet",
        default_endpoint="http://127.0.0.1:8546",
        decimals=18,
        chain_id=56,
        finality_depth=15,
        notes="BSC node software behind the same EVM adapter; a second devnet by default",
    ),
    "bitcoin": ChainSpec(
        key="bitcoin",
        kind=BITCOIN,
        name="Bitcoin",
        symbol="BTC",
        network="regtest",
        default_endpoint="http://127.0.0.1:18443",
        decimals=8,
        finality_depth=6,
        notes="Bitcoin Core regtest; scripts only, no general smart contracts",
        address_versions={"p2pkh": 0x6F, "p2sh": 0xC4},
        bech32_hrp="bcrt",
    ),
    "litecoin": ChainSpec(
        key="litecoin",
        kind=BITCOIN,
        name="Litecoin",
        symbol="LTC",
        network="mainnet",
        default_endpoint="http://127.0.0.1:9332",
        decimals=8,
        finality_depth=6,
        notes=(
            "litecoind speaks the same RPC as bitcoind; no litecoind ran on this "
            "machine, so the parameters come from Litecoin's chainparams, not a live node"
        ),
        address_versions={"p2pkh": 0x30, "p2sh": 0x32, "p2sh2": 0x05},
        bech32_hrp="ltc",
    ),
    "dogecoin": ChainSpec(
        key="dogecoin",
        kind=BITCOIN,
        name="Dogecoin",
        symbol="DOGE",
        network="mainnet",
        default_endpoint="http://127.0.0.1:22555",
        decimals=8,
        finality_depth=6,
        notes=(
            "dogecoind speaks the same RPC as bitcoind; Dogecoin has no segwit, so "
            "no bech32 addresses and no P2WPKH spends here"
        ),
        address_versions={"p2pkh": 0x1E, "p2sh": 0x16},
    ),
    "cosmos": ChainSpec(
        key="cosmos",
        kind=COSMOS,
        name="Cosmos Hub",
        symbol="ATOM",
        network="mainnet",
        default_endpoint="http://127.0.0.1:1317",
        decimals=6,
        finality_depth=1,
        notes=(
            "any Cosmos SDK chain's REST gateway; no gaiad ran on this machine, so the "
            "adapter is tested against the documented REST shapes, not a live node"
        ),
        denom="uatom",
    ),
    "solana": ChainSpec(
        key="solana",
        kind=SOLANA,
        name="Solana",
        symbol="SOL",
        network="localnet",
        default_endpoint="http://127.0.0.1:8899",
        decimals=9,
        finality_depth=32,
        notes="solana-test-validator; programs, not EVM contracts",
    ),
}


def get_chain_spec(key: str) -> ChainSpec:
    try:
        return CHAIN_SPECS[key]
    except KeyError:
        known = ", ".join(sorted(CHAIN_SPECS))
        raise ConfigError(f"unknown chain {key!r}; known chains: {known}") from None


def chains_of_kind(kind: str) -> list[ChainSpec]:
    return [spec for spec in CHAIN_SPECS.values() if spec.kind == kind]


def merge_specs(
    base: Mapping[str, ChainSpec], entries: Iterable[Mapping[str, Any]]
) -> dict[str, ChainSpec]:
    """The built-in chains plus whatever the config file declares.

    A config entry with a built-in key replaces that entry: that is how you
    point the ethereum adapter at a different devnet without editing code. A
    new key is simply added.
    """
    specs: dict[str, ChainSpec] = dict(base)
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ConfigError(f"chain_specs entries must be objects, got {type(entry).__name__}")
        spec = ChainSpec.from_mapping(entry)
        specs[spec.key] = spec
    return specs


def resolve_spec(specs: Mapping[str, ChainSpec], key: str) -> ChainSpec:
    if key in specs:
        return specs[key]
    known = ", ".join(sorted(specs))
    raise ConfigError(f"unknown chain {key!r}; known chains: {known}")
