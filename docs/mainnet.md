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

## 6. The first mainnet run, step by step

This is what someone with a synced node and the machine `hardware.md` describes
would do. **None of it was run against a mainnet node here.** The machine this
was built on has 1 GB of RAM and no synced node of any chain, so every mainnet
number below is a range from documentation, and every step is the same command
that was run against a devnet.

1. **Sync the node first, alone.** Start it, let it finish, confirm
   `eth_blockNumber` / `getblockcount` stops moving forward faster than the
   chain produces blocks. chainlab adds nothing to a node that is still syncing
   and will just read a moving target.
2. **Write the config**, one chain at a time. Start with one.
3. **`chainlab doctor`** then **`chainlab status --chain <chain>`**. If the
   height is not what the node's own CLI says, stop and look, do not index.
4. **Index a small range first**, not the whole chain:
   `chainlab index run --chain ethereum --start 21000000 --end 21001000`.
   Then look at the size: `du -h chainlab.sqlite3`, and at
   `chainlab analysis overview --chain ethereum`. Decide the next range from a
   measured number, not from this document.
5. **Index in ranges, not in one command.** A mainnet Ethereum node produces
   roughly 7,200 blocks a day, and a full historical index is a project. Pick
   the range you actually need: since a contract deployed, since an address was
   funded, the last N days.
6. **Check the reorg machinery on real data.** After the first range,
   `chainlab index reorgs --chain <chain>` should be empty and
   `chainlab analysis overview` should show a finalized height close to the tip
   minus the chain's finality depth. If reorg events appear on the first day,
   that is normal on an L2 or a young chain; read them, do not suppress them.
7. **Snapshot the database** before long runs (`cp chainlab.sqlite3
   chainlab.sqlite3.bak`, or `sqlite3 chainlab.sqlite3 ".backup …"`). SQLite in
   WAL mode is safe to copy while running if you use `.backup`.
8. **Keep reading from the node, not from the index, for balances.** The index
   knows what it has seen; the node knows the current state. `chainlab balance`
   asks the node; `chainlab analysis` answers from the index and says so.
9. **Do not sign with it.** chainlab's secp256k1 is pure Python and not
   constant-time. Reading and analysing is what it is for on mainnet; sign
   elsewhere.
10. **Watch the disk.** SQLite grows with the range you index; leave room for
    the database plus its WAL plus a backup copy.

What will bite, in order of likelihood: a node that is still syncing (step 1),
an endpoint on another machine without `allow_nonlocal` (step 2), a range so
large that the first run takes hours (step 4-5), and a mainnet address balance
lookup on Bitcoin that takes minutes because `scantxoutset` scans the UTXO set.

## 7. Keeping it honest

Run `chainlab doctor` and `chainlab status` after any change. If a chain is
unreachable, chainlab says so and keeps serving the others; it does not fall
back to a public endpoint, ever.
