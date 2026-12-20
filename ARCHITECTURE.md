# Architecture

chainlab is one process with a small number of parts, and every one of them
talks to something you run yourself.

```mermaid
flowchart TB
  subgraph yours["your machine"]
    subgraph nodes["nodes you run"]
      btc["bitcoind<br/>regtest / mainnet"]
      evm["anvil or geth<br/>devnet / mainnet"]
      bnb["BSC node<br/>devnet / mainnet"]
      sol["solana-test-validator<br/>localnet / mainnet"]
    end

    subgraph chainlab["chainlab"]
      adapters["adapters<br/>evm · bitcoin · solana"]
      policy["endpoint policy<br/>local only, no hosted providers"]
      indexer["indexer<br/>block walker"]
      db[("SQLite<br/>blocks, transactions,<br/>logs, transfers")]
      analysis["analysis<br/>activity, balances, counts"]
      api["REST API<br/>127.0.0.1:8080"]
      web["dashboard<br/>no CDN, no build step"]
      contracts["contract toolkit<br/>deploy · call · events"]
      signing["local signing<br/>secp256k1 · ed25519"]
    end
  end

  btc --> policy
  evm --> policy
  bnb --> policy
  sol --> policy
  policy --> adapters
  adapters --> indexer
  indexer --> db
  db --> analysis
  adapters --> api
  analysis --> api
  api --> web
  contracts --> adapters
  signing --> contracts
  signing --> adapters
```

## The parts

**Endpoint policy.** Every JSON-RPC call goes through one client
(`src/chainlab/rpc.py`). Before a socket opens, the URL is checked: only
`http`/`https`, never a known hosted provider or explorer (refused even if
asked), and not another machine unless that chain's config says
`allow_nonlocal`. The tests assert that no other module in the package even
mentions those provider names.

**Adapters.** One interface (`adapters/base.py`) with four implementations:
`evm.py` serves Ethereum and BNB Chain because they speak the same JSON-RPC,
`bitcoin.py` speaks Bitcoin Core, `solana.py` speaks a validator. Each adapter
declares what it can and cannot do rather than pretending a missing feature is
an empty result: an EVM node keeps no address index, so `history` answers with
"use the indexer".

**Indexer.** Walks blocks from the node and writes normalised rows into SQLite:
blocks, transactions, per-output rows for Bitcoin and Solana, contract logs,
and ERC-20 style transfers decoded from `Transfer` events. Re-running is safe;
a reorg at the tip replaces the block whose hash changed.

**Analysis.** SQL over the local index: address activity, balance snapshots,
transactions per day, token transfer summaries, contract event queries, top
addresses. Sums are done in Python so large integers stay exact.

**Contract toolkit.** `contracts/evm.py` encodes a call or a deployment from a
`forge`/`solc` artifact, signs it with a development key, broadcasts it and
waits for the receipt; it also decodes return values and events. Compilation is
not reimplemented: Foundry or `solc` does that, and both are free software.
`contracts/solana.py` builds program invocations; deploying a program uses the
Solana CLI, because the BPF loader's multi-step deploy is not reimplemented
here.

**Signing.** `crypto/` holds pure-Python secp256k1 (RFC 6979, low-s, recovery
ids), ed25519 (RFC 8032), keccak-256, RIPEMD-160, base58check, bech32 and
bech32m, and RLP. `tx/` turns those into EIP-155, EIP-1559, Bitcoin P2PKH and
P2WPKH transactions, and Solana legacy messages. No private key ever leaves the
process; nothing is signed by a remote service.

**API and dashboard.** `api/server.py` is a `ThreadingHTTPServer` whose routing
is a pure function, so the tests exercise every route without opening a socket.
The dashboard is three static files with no CDN, no external font and no
telemetry, so it renders on a machine with no internet at all.

## What is deliberately not here

- No explorer client, no hosted RPC client, no price feed, no telemetry.
- No consensus, no node management beyond a compose file: run your own node.
- No wallet storage: keys are development keys, generated locally, printed
  once, and the warning travels with them.
- No reimplementation of solc, cargo or the Solana CLI.
