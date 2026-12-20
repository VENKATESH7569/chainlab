# Switching to a mainnet node you run yourself

chainlab never ships a mainnet endpoint. There is no public RPC in the
defaults, and adding one would be refused by the endpoint policy. You point it
at a node you run, which means running one.

Everything below is configuration plus a node you already know how to run.
The code path does not change: same adapter, same commands.

## 1. Run the node

- **Bitcoin**: Bitcoin Core with `txindex=1` and, ideally, no pruning.
- **Ethereum**: an execution client plus a consensus client, fully synced.
- **BNB Smart Chain**: the official BSC node, fully synced.
- **Solana**: an RPC-mode validator, or `solana-test-validator` for development.

See [hardware.md](hardware.md) for what that costs.

## 2. Point chainlab at it

`chainlab.json` in the directory you run from, or `CHAINLAB_CONFIG`:

```json
{
  "database": "/var/lib/chainlab/chainlab.sqlite3",
  "chains": {
    "ethereum": {"endpoint": "http://127.0.0.1:8545"},
    "bitcoin": {"endpoint": "http://127.0.0.1:8332", "cookie_file": "~/.bitcoin/.cookie"},
    "bnb": {"endpoint": "http://127.0.0.1:8575"},
    "solana": {"endpoint": "http://127.0.0.1:8899"}
  }
}
```

Environment overrides exist for every field:
`CHAINLAB_<CHAIN>_ENDPOINT`, `_USERNAME`, `_PASSWORD`, `_COOKIE_FILE`, and
`CHAINLAB_ALLOW_NONLOCAL=1` for nodes on another machine in your own network.

`chainlab doctor` prints the policy decision for each endpoint before it tries
anything, so a typo shows up as a refusal rather than a mystery.

## 3. Node on another machine?

Set `allow_nonlocal` for that chain only:

```json
{"chains": {"bitcoin": {"endpoint": "http://192.168.1.20:8332", "allow_nonlocal": true}}}
```

That is the one place the local-only rule can be relaxed, and it is per chain
on purpose. Hosted providers and explorers stay refused even then.

## 4. What changes on mainnet

- **Bitcoin address balances** go through `scantxoutset`, which scans the whole
  UTXO set: seconds to minutes, not milliseconds. The balance object says so.
- **Indexing is slow the first time.** A mainnet Ethereum node produces about
  7,200 blocks a day; a full historical index is a project, not a command.
  Index the range you care about:
  `chainlab index run --chain ethereum --start 21000000 --end 21001000`.
- **Disk for the index grows.** SQLite is fine for millions of rows; for tens
  of millions, plan the disk and consider the Postgres path below.
- **Keys.** Development keys are for devnets. chainlab signs locally, but its
  crypto is not constant-time; do not sign valuable mainnet transactions with
  it. Use it to read and analyse, and sign elsewhere.

## 5. Postgres instead of SQLite

SQLite is the default because it needs nothing. If you outgrow it, the schema
in `src/chainlab/indexer/schema.sql` is plain SQL, and the indexer talks to SQL
through one class (`Database` in `indexer/db.py`), which is the thing to swap.
That port is not written here, and this document will not pretend it is.

## 6. Keeping it honest

Run `chainlab doctor` and `chainlab status` after any change. If a chain is
unreachable, chainlab says so and keeps serving the others; it does not fall
back to a public endpoint, ever.
