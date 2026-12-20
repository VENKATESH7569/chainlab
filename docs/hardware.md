# What running the nodes actually costs

chainlab is free software. The nodes it reads are not free to run: they are
full copies of public blockchains, and they cost disk, bandwidth, electricity
and time. This page exists so nobody starts this project expecting a laptop to
sync Ethereum.

Figures below are orders of magnitude as of late 2026. They grow every month.
Check the node project's own documentation for today's exact number before you
buy a disk.

## Bitcoin

| | Full node | Pruned node |
| --- | --- | --- |
| Disk | ~650-750 GB | ~10 GB (keeps the last N blocks) |
| RAM | 2-4 GB | 2-4 GB |
| Sync | 1-3 days on a decent connection | same initial sync |
| Bandwidth | ~200 GB during sync, then steady upload | same |

Pruning keeps validation but throws away old blocks, which means
`getrawtransaction` only works for recent ones. chainlab's indexer wants old
blocks, so a pruned node and a full index are in tension: either keep the
blocks or accept that the index can only go back as far as the node can.

`txindex=1` is required for transaction lookups by id. It costs a few tens of
gigabytes more.

## Ethereum

An Ethereum node is two programs now: an execution client (geth, nethermind,
reth) and a consensus client (prysm, lighthouse, teku, nimbus).

| | Full node | Archive node |
| --- | --- | --- |
| Disk | ~1.3-1.8 TB | ~15 TB+ |
| RAM | 16 GB minimum, 32 GB comfortable | 32 GB+ |
| Sync | 2-5 days | a week or more |
| Bandwidth | hundreds of GB during sync | more |

The consensus client adds its own few hundred gigabytes and needs a steady
connection to peers. Archive mode is only needed if you want historical state
(balances at arbitrary past blocks); chainlab does not require it.

## BNB Smart Chain

| | Full node | Snap/fast sync |
| --- | --- | --- |
| Disk | ~1.5 TB | ~200-400 GB to start, growing |
| RAM | 32 GB recommended | 16-32 GB |
| Sync | 1-3 days | hours with a snapshot |

BNB Chain's blocks are large and frequent; the disk grows faster than
Ethereum's. The official node (`ghcr.io/bnb-chain/bsc`) is the same software
family as geth, which is why chainlab serves it with the same EVM adapter.

## Solana

| | RPC node | Test validator |
| --- | --- | --- |
| Disk | ~300 GB+ ledger, growing fast | a few GB |
| RAM | 128 GB+ recommended for an RPC node | 2-4 GB |
| Sync | hours to days | seconds |

A Solana validator is the heaviest of the four per unit of usefulness, because
Solana produces far more ledger data per day than the others. The test
validator in `docker-compose.yml` is the development path and needs almost
nothing; a mainnet RPC node needs a server, not a laptop.

## Electricity and bandwidth

A machine running a full Ethereum or BNB node draws roughly 100-200 W
continuously, which is on the order of 900-1,800 kWh a year. Bandwidth is
usually tens to hundreds of gigabytes a month of upload. Neither is included in
"free software", and both are real money on a home connection.

## What the development setup costs

Regtest, anvil and localnet together use a few hundred megabytes of disk and
run comfortably in 1-2 GB of RAM. That is what `docker compose up -d bitcoind
evm-devnet` gives you, and it is why it is the default.

## A sane progression

1. **Develop on devnets.** Regtest, anvil, localnet. Nothing here needs more
   than a small VM.
2. **Run one mainnet node at a time.** Start with Bitcoin pruned, or an EVM
   full node, on a machine with an NVMe disk.
3. **Only then** add a second chain, and only if you actually query it.

Nothing in chainlab requires all four chains to be running. A chain whose node
is down shows as unreachable and the rest keeps working.
