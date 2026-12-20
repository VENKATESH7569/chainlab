"""Chain registry.

Each entry names a chain, the kind of node software behind it and the local
endpoint chainlab talks to by default. The defaults are development chains:
anvil/geth dev mode for EVM, bitcoind regtest, solana-test-validator. Mainnet
endpoints are deliberately absent; you add your own in a config file.
"""

from __future__ import annotations

from dataclasses import dataclass

from chainlab.errors import ConfigError

EVM = "evm"
BITCOIN = "bitcoin"
SOLANA = "solana"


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

    @property
    def is_evm(self) -> bool:
        return self.kind == EVM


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
