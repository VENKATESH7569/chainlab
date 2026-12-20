# Changelog

## 0.1.0

First release.

- Adapters for Ethereum, BNB Smart Chain, Bitcoin and Solana, behind one
  interface, with per-chain capabilities declared rather than faked.
- Endpoint policy that refuses hosted RPC providers and explorers by name, and
  refuses non-local hosts unless a chain's config allows them.
- Pure-Python crypto: keccak-256, secp256k1 with RFC 6979 and recovery ids,
  ed25519, RIPEMD-160, base58check, bech32 and bech32m, RLP.
- Transactions: EIP-155, EIP-1559, Bitcoin P2PKH and P2WPKH with BIP143 and
  legacy sighash, Bitcoin Script encode/decode, Solana legacy messages.
- Contract toolkit: EVM deploy, call, send and events from a Foundry or solc
  artifact, plus `chainlab contracts build` to run the Foundry compiler you
  installed; Solana program invocation through `simulateTransaction`.
- Indexer: SQLite schema, block walker, reorg handling at the tip, ERC-20
  style transfer extraction from `Transfer` events.
- Analysis: address activity, balance snapshots, daily transaction counts,
  token transfer summaries, contract event queries, top addresses.
- Local REST API and a dashboard with no CDN and no build step.
- CLI with `selftest` (16 published vectors, offline) and `doctor`.
- 247 tests, sockets blocked in every one, ruff and mypy clean.
