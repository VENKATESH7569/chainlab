# Verification record

This is what was actually run, on what, with the outputs. If a claim in the
README is not in this file, it is a documented intention, not a measurement.

## The machine

- Python 3.10.12, Linux, one CPU, 1 GB of RAM, no Docker.
- Foundry `anvil` 1.5.1 (devnet), Bitcoin Core v28.1.0 (`bitcoind`, regtest,
  `txindex=1`), both run natively because no Docker exists here.
- No Solana validator: 1 GB of RAM is not enough for one, so the Solana adapter
  is verified against recorded JSON-RPC shapes and its transaction bytes are
  cross-checked against `solders`. The fixture file says so itself.

## 1. Offline suite

```
python -m pytest              # 247 tests, sockets blocked in every test
ruff check src tests scripts  # clean
mypy                          # clean, 36 source files
python -m chainlab selftest   # 16/16 published vectors
```

The socket block is in `tests/conftest.py`: a test that tries to open a
connection fails instead of quietly reaching the internet.

## 2. EVM: deploy and call on a real devnet

`python scripts/live_evm_check.py` against `anvil --chain-id 31337`:

- status: chain id 31337, height 0, chain id matches the spec
- block 0: 0 transaction(s)
- balance of the anvil account: 10000 ETH
- deploy: `Counter` at `0x5FbDB2315678afecb367f032d93F642f64180aa3`, transaction `0x603457572e7e3bbce971be241aab55dd4c38c9f85a7746dfe21e816a844c9ca8`, status confirmed, gas 349347
- `count()` before: 7, owner `0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266`
- `increment()`: transaction `0x2de89487b9bcacfb443f27947a3909a2a7761b078f6c447b96d37ebb7fed2b5b`, status confirmed
- `count()` after: 8
- a call from a non-owner: `RpcError: eth_estimateGas: execution reverted: only owner (code 3)`
- the same call forced through with a gas limit: status failed
- event `Incremented(address,uint256)` decoded from the log: {"topic1": "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266", "data0": 8}
- block bundle: 1 transaction(s), 0 log(s), fees and statuses from receipts

Every one of those responses was also recorded into
`tests/fixtures/ethereum/devnet.json` and is replayed by the offline tests.

## 3. Bitcoin: build, sign and broadcast on real regtest

`python scripts/live_bitcoin_check.py` against `bitcoind -regtest -txindex=1`:

- node status: chain regtest, height 0 at start
- after mining 101 blocks and funding two development keys: height 101
- balance of key A by `scantxoutset`: 1 BTC; script type p2wpkh; scantxoutset scans the whole UTXO set, so it is exact but slow on mainnet
- UTXOs: [{"txid": "2272659ce0d0aa2013ec7ddbe68fea94787eff91dbcc20c02d8580b98b750d51", "vout": 1, "value": 100000000, "height": 102}]
- built a P2WPKH spend of 0.4 BTC to key B with a 2000 satoshi fee, signed it
  with chainlab's own code, and broadcast it: `fb37a8910eaf1babc172982cad800d291912d7c387c6d6b6e3b8db22c8386652`
- the txid from the node equals the txid chainlab computed: True
- balances after mining it: A 0.59998 BTC; script type p2wpkh; scantxoutset scans the whole UTXO set, so it is exact but slow on mainnet, B 0.4 BTC; script type p2wpkh; scantxoutset scans the whole UTXO set, so it is exact but slow on mainnet
- transaction read back: height 103, value 99998000 satoshi, status confirmed
- script read of key B's address: type p2wpkh, asm ["OP_0", "531260aa2a199e228c537dfa42c82bea2c7c1f4d"]

Recorded into `tests/fixtures/bitcoin/regtest.json` and replayed offline.

## 4. Solana

- `scripts/crosscheck_solana.py` against `solders`: public key, compiled
  message, signature and full transaction all byte-identical.
- The adapter is tested against `tests/fixtures/solana/localnet.json`, written
  from the documented JSON-RPC shapes, not captured from a validator.
- `chainlab selftest` includes those bytes as fixed vectors.

## 5. Indexer, API, dashboard

Against the two live nodes:

- `chainlab index run --chain bitcoin --start 0 --end 220` indexed 104 blocks,
  106 transactions and 107 outputs into SQLite.
- `chainlab index run --chain ethereum --limit 40` indexed 4 blocks, 3
  transactions and the contract log from the deployment.
- `chainlab analysis top --chain bitcoin` returned the miner address with 206
  received transactions and the funded key with 2.
- `chainlab serve` answered `/api/version`, `/api/chains`, `/api/index/bitcoin`
  and the analysis routes; the dashboard rendered both live heights, a real
  balance lookup and the index status. The screenshot in the README was taken
  from that session (`docs/dashboard.png`).

## 6. Reorg correction, on real devnets

`scripts/live_reorg_check.py` builds a reorg on a real node and checks that the
index repairs itself. Not a fake adapter, not a mocked hash.

**EVM, anvil.** Indexed the devnet, took an `evm_snapshot`, sent a transfer,
mined it, indexed again (height 2), then `evm_revert` and sent a
different transfer. The node's block at height 1 and everything above it came
back with different hashes. The next `index_range()` found the divergence,
recorded one reorg event (fork height 1, depth 2), deleted
the orphaned rows and re-indexed:

- old block hash `0x86e700267dfe338b…` replaced by `0x61c24b11f5cd29b1…`
- the orphaned transaction: 0 rows left in the index
- the replacement transaction: 1 row, at the right height

**Bitcoin, regtest.** Indexed 102 blocks to height 101, then
`invalidateblock` on the tip and mined a different block on the same parent.
The next `index_range()` recorded one reorg (fork height 101,
depth 1), dropped the orphaned coinbase
(`425781124f805ebfbd…`, 0 rows left) and indexed the
replacement (`b690dcf69924a68a41…`). Blocks below the fork were untouched.

The node was left as found with `reconsiderblock`. Both runs are reproducible
with the commands below; the raw output is saved in `docs/reorg-run.json`.

Finality: `finalized_height` is read from the node where it can be
(`eth_getBlockByNumber("finalized")`, `getSlot` at `finalized` commitment) and
otherwise computed as height minus the chain's finality depth (bitcoin 6,
bnb 15, solana 32, ethereum 0). On regtest the index reported
finalized height 96 at tip 101.

## 7. Tokens, NFTs and a marketplace, on a real devnet

`scripts/devnet_lifecycle.py` deploys the five example contracts to anvil and
drives the whole flow. 51 checks, all of them assertions on
what the node returned, none of them a print of a happy path. Raw output:
`docs/token-run.json`.

What the run proved, on chain:

- **ERC-20**: mint, transfer, approve, `transferFrom`; balances
  0x5FbDB231… ended at 900 / 60 / 40 tokens for creator,
  seller and buyer, allowance spent to zero. Reverts checked by reason string:
  `balance too low`, `cap exceeded`, `not the owner`.
- **ERC-721**: three mints against a cap of three, `tokenURI` = baseURI + id,
  `royaltyInfo(1, 1 ether)` = 5% to the creator, ERC-165 answers true for
  ERC-721 and false for ERC-1155. Reverts: `sold out`, `wrong owner`,
  `not allowed`.
- **ERC-1155**: batch mint of ids 1–3, a single transfer and a batch transfer;
  `balanceOfBatch` returned [5, 5, 15]. Reverts: `balance too low`, `sold out`.
- **Fixed price sale**: the seller deposited a token, the buyer paid exactly
  0.1 ETH and received it, the seller's balance moved by exactly 0.1 ETH, a
  cancel returned the token. Reverts: `not listed`, `not the seller`,
  `wrong payment`, `sale not approved`.
- **Marketplace**: listed at 1 ETH, bought. The creator received
  0.05 ETH royalty, the fee recipient 0.025 ETH, the seller 0.925 ETH, each
  checked as an exact wei delta; the `Purchased` event was decoded and matched.
  Reverts: `wrong owner`, `price is zero`, `not listed`, `wrong payment`,
  `not the seller`.
- **A failed transaction that was really mined**: a reverted `buy` sent with an
  explicit gas limit came back with receipt status 0, so the failure path was
  exercised as a transaction and not only as a simulation.

And on the index side, from the same devnet:

- the registry identified the three tokens as `erc20` (symbol `CLB`, 18
  decimals), `erc721` (symbol `CLB-NFT`) and `erc1155`;
- transfer counts: 3 ERC-20, 8
  ERC-721 and 7 ERC-1155 rows over 27
  blocks and 24 logs;
- NFT ownership matched the chain (ids 1 and 3 bought, id 2 returned by the
  cancel), ERC-20 balances matched to the wei, ERC-1155 balances were correct
  per holder and per id, and the batch mint was one row per id.

## 8. Contract verification without an explorer

`scripts/verify_contracts.py` compares each deployed contract with the artifact
it was built from: the code is there, it matches the artifact's runtime
bytecode with the constructor's immutable slots masked at the offsets the
compiler recorded, and the constructor's work shows in the getters. Raw output:
`docs/contract-verify.json`.

All five matched, with 5
code hashes recorded. This is not source verification: it proves the deployed
code is that artifact, not that the artifact came from the source in this
repository. The script prints that caveat with its own results.

## What was NOT verified here

- **`docker compose up`.** No Docker on this machine. The file is valid YAML,
  every service has a health check, and the image names were checked against
  the projects' own documentation, but it has not been started.
- **A mainnet node of any chain.** Same code path, much bigger machine.
- **A Solana validator.** See above; the adapter's parsing is tested, its
  bytes are cross-checked, its live behaviour is not.
- **Any of these contracts on a mainnet.** They are unaudited teaching
  contracts; see `contracts/README.md`. Nothing here deploys them anywhere
  but a local devnet.
- **A Solana validator, so SPL transfers come from recorded shapes.** The
  parsing is tested against the documented `jsonParsed` encoding; no
  validator ran here. Metaplex metadata is not read at all.
- **Source verification the way an explorer does it.** `verify_contracts.py`
  compares deployed code with an artifact, not the artifact with a source
  tree.
- **Compiling the example Solana program.** No Rust or Solana toolchain here.
- **`cargo build-sbf` output.** Same reason.
- **Anything about the economics of running nodes.** `docs/hardware.md` states
  ranges and says they are ranges.

## Reproducing this

```bash
# nodes
bitcoind -regtest -datadir=/tmp/btcreg -txindex=1 -rpcuser=dev -rpcpassword=dev -daemon
anvil --port 8545 --chain-id 31337 &

# the live checks
python scripts/live_evm_check.py
python scripts/live_bitcoin_check.py
python scripts/live_reorg_check.py    # reorgs both devnets and checks the repair
python scripts/devnet_lifecycle.py    # tokens, NFTs, marketplace: 51 checks
python scripts/verify_contracts.py    # deployed code against the artifacts
```

Recorded: 2026-12-20, from the sessions that also produced the fixtures.
Reorg section added the same day, from a second session on the same nodes.
