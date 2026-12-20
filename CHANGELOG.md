# Changelog

## Unreleased

- The devnet CI job is green. Its first two runs failed at the reorg step
  because the script depended on node state a fresh runner does not have: a
  `getnewaddress` that needs a wallet the node could not pick, and a replacement
  transaction signed by the wrong account with a reused nonce. Both are fixed,
  the script now asserts the rebuilt height instead of assuming it, and its
  failure record names the chain, the exception and the frames. No library
  change; the 0.2.0 package is unaffected. `docs/ci.md` has the detail.

## 0.2.0

Everything below was built on a machine with no Docker, no synced mainnet node,
no Solana validator and no CI runner. Where a claim rests on a real node, the
node was a local devnet, and `docs/verification.md` records the runs with their
raw output in `docs/`.

### Reorg handling and finality

- The indexer verifies stored block hashes against the node before extending the
  index, finds the earliest divergence in a window of `max(depth + 1, 12)`
  blocks, records a `reorg_events` row, deletes the orphaned rows from that
  height up and re-indexes. `chainlab index reorgs` and
  `GET /api/index/{chain}/reorgs` expose the history.
- `finalized_height` comes from the node where it exposes one
  (`eth_getBlockByNumber("finalized")`, `getSlot` at finalized commitment) and
  otherwise from the chain's finality depth (bitcoin 6, bnb 15, solana 32,
  ethereum 0).
- **Verified on real nodes**: a genuine `evm_revert` reorg on anvil and a
  genuine `invalidateblock` reorg on bitcoind regtest, both corrected with the
  orphaned rows gone and the replacement rows indexed
  (`scripts/live_reorg_check.py`, `docs/reorg-run.json`).

### Token standards

- ERC-20, ERC-721, ERC-1155 and SPL transfers are first-class in the index, with
  a `tokens` registry filled by asking each contract (ERC-165, symbol, decimals,
  totalSupply) instead of guessing from an event shape. `unknown` is a recorded
  answer when a contract will not say.
- `token_transfers` is keyed by `(chain, txid, log_index, sub_index)`, so an
  ERC-1155 `TransferBatch` is one row per id. New views `v_token_transfers` and
  `v_nft_owners`. An index from 0.1.0 migrates in place.
- New analysis topics and routes: `token-transfers`, `token-balances`, `nft`,
  and the registry alongside the token summary.
- **Verified on a real devnet**: three contracts deployed to anvil, transfers
  decoded from their logs, registry standards and decimals read back from the
  contracts, NFT ownership and balances matched against the chain
  (`scripts/devnet_lifecycle.py`, `docs/token-run.json`).
- **Recorded shapes, not a validator**: SPL transfers are parsed from the
  documented `jsonParsed` instruction encoding and tested against it. A bare
  `transfer` carries no mint and is skipped rather than filed under an empty
  token; Metaplex metadata is not read at all. `docs/tokens.md` says so.

### Example contracts (devnet only)

- `contracts/`: ERC-20, ERC-721 with metadata and an EIP-2981 royalty, ERC-1155,
  a fixed-price sale and a marketplace with royalties and a capped fee. Solidity
  0.8.24, no OpenZeppelin, artifacts committed.
- **These are unaudited teaching contracts.** `contracts/README.md` says so in
  its first paragraph: not audited, not upgradeable, never deployed to a mainnet
  by this project, not something to sell anything with, and a real launch needs
  an independent audit and legal advice.
- 51 checks against anvil covering mint to the cap, list, buy, cancel, the
  creator royalty, the platform fee and the seller proceeds to the wei, a decoded
  `Purchased` event, one really reverted transaction mined with status 0, and
  every failure path by revert string.
- `scripts/verify_contracts.py` compares deployed code with the artifacts
  (immutable slots masked at the compiler's recorded offsets) and reads the
  constructor state back. It states in its own output that this is not source
  verification.

### Chains are configuration

- `chain_specs` in `chainlab.json` adds or overrides a chain: kind, chain id,
  symbol, decimals, finality depth, endpoint. The adapter is chosen by kind, and
  the CLI and API read the configured list. `examples/chains.evm.json` ships
  Polygon, Arbitrum, Base and Optimism with conservative finality depths.
- **Verified**: a chain declared only in JSON gets an adapter and appears in the
  API, and its name appears nowhere in `src/` (`tests/test_chain_config.py`).
- Bitcoin-family chains are parameters: `address_versions` (p2pkh, p2sh, and
  Litecoin's second p2sh) and `bech32_hrp`. Litecoin and Dogecoin ship as specs.
  **Verified**: address construction and decoding for both, refusal of a Bitcoin
  address on them, refusal of segwit on Dogecoin, and the adapter using a spec's
  bytes for a balance lookup. **Not verified**: no litecoind or dogecoind ran
  here.

### Cosmos, and Cardano

- A Cosmos adapter over a node's REST gateway: height, block, balances in the
  chain's own denom, a transaction by hash, and any module query as a REST path.
  The HTTP client lives in `rpc.py`, so the endpoint policy covers it and a
  hosted gateway is refused. Signing and broadcasting are refused with a reason,
  and block transactions are marked `decoded: False` rather than invented.
  **Recorded shapes, not a live node**: no gaiad ran here.
- Cardano is **not implemented**, and `kind: "cardano"` is rejected at load
  time. A cardano-node speaks Ouroboros over a local socket, and the convenient
  HTTP surfaces are hosted services this project refuses. `docs/cosmos-cardano.md`
  explains what a real implementation would take.

### Tooling, CI and docs

- ABI codec: static arrays encode and decode (an ERC-1155 batch needs them),
  cross-checked against `cast calldata`.
- `scripts/devnets.sh` starts and stops anvil and bitcoind regtest from one
  place; a new CI job runs it and the five live checks. **That job has not been
  executed** — there is no runner here — and `docs/ci.md` says so, with the
  measured sizes that make the case it fits. Solana localnet stays a documented
  local target.
- New documents: `docs/chains.md`, `docs/bitcoin-family.md`,
  `docs/tokens.md`, `docs/cosmos-cardano.md`, `docs/ci.md`,
  `contracts/README.md`, and a mainnet runbook in `docs/mainnet.md`.
- 311 tests (from 247), sockets blocked in every one, ruff and mypy clean.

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
