"""Adapters: one interface, four chains, all of them your own nodes."""

from __future__ import annotations

from chainlab.adapters.base import BlockBundle, ChainAdapter, NormalizedLog, NormalizedTransaction
from chainlab.adapters.bitcoin import BitcoinAdapter
from chainlab.adapters.cosmos import CosmosAdapter
from chainlab.adapters.evm import EvmAdapter
from chainlab.adapters.solana import SolanaAdapter
from chainlab.chains import BITCOIN, CHAIN_SPECS, COSMOS, EVM, SOLANA, ChainSpec, resolve_spec
from chainlab.config import ChainConfig, Config
from chainlab.errors import ConfigError

__all__ = [
    "BitcoinAdapter",
    "BlockBundle",
    "ChainAdapter",
    "CosmosAdapter",
    "EvmAdapter",
    "NormalizedLog",
    "NormalizedTransaction",
    "SolanaAdapter",
    "create_adapter",
]


def create_adapter(
    chain_key: str, config: ChainConfig, specs: dict[str, ChainSpec] | None = None
) -> ChainAdapter:
    """Pick the adapter from the chain's kind, never from its name."""
    spec = resolve_spec(specs or CHAIN_SPECS, chain_key)
    if spec.kind == EVM:
        return EvmAdapter.from_config(spec, config)
    if spec.kind == BITCOIN:
        return BitcoinAdapter.from_config(spec, config)
    if spec.kind == SOLANA:
        return SolanaAdapter.from_config(spec, config)
    if spec.kind == COSMOS:
        return CosmosAdapter.from_config(spec, config)
    raise ConfigError(f"no adapter for chain kind {spec.kind!r}")


def adapters_from_config(config: Config) -> dict[str, ChainAdapter]:
    return {
        key: create_adapter(key, config.chain(key), config.specs) for key in config.chains
    }
