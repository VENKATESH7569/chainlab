# Tokens in the index

Four standards, one shape. The indexer turns a transfer event or a token
instruction into a row, and the registry turns that row into something a human
can read.

## What is recorded

| Standard | Where it comes from | Amount | `token_id` |
| --- | --- | --- | --- |
| ERC-20 | `Transfer(address,address,uint256)`, three topics | data word | `NULL` |
| ERC-721 | the same signature, four topics, id indexed | `1` | the id |
| ERC-1155 | `TransferSingle` / `TransferBatch` | value word | the id |
| SPL | `spl-token` parsed `transfer` / `transferChecked` instructions | amount | `NULL` (the mint is the token) |

The ERC-20 and ERC-721 events share a signature. What separates them is the
number of topics: a standard ERC-721 indexes the token id, so the event has
four topics and no data. A contract that does not index its id looks exactly
like an ERC-20 transfer of 1, and the classifier says ERC-20. That is a real
limit of the event shape, not a bug, and the registry is the tie-breaker: it
asks the contract with ERC-165 and records what it says.

An ERC-1155 batch becomes one row per (id, amount) pair, in the order the
contract emitted them, sharing `(txid, log_index)` and told apart by
`sub_index`. That is why the table's primary key is
`(chain, txid, log_index, sub_index)`.

## The registry

`tokens` holds one row per contract or mint: standard, symbol, name, decimals,
total supply, and where the answer came from (`node (eth_call)`,
`node (getAccountInfo jsonParsed)`, or `node did not answer`). The indexer asks
once per token per run and never guesses:

- EVM: `supportsInterface` for ERC-721 (`0x80ac58cd`) and ERC-1155
  (`0xd9b67a26`), then `decimals()`, `symbol()`, `name()`, `totalSupply()`.
- Solana: the mint account, for decimals and supply. A mint with zero decimals
  and a supply of one is labelled `spl-nft` by SPL convention.

A token that answers nothing is stored with standard `unknown` and no decimals.
A row that says "unknown" is more useful than a row that says "probably an
ERC-20".

## Queries

```bash
chainlab analysis tokens          --chain ethereum            # registry + per-token counts
chainlab analysis token-transfers --chain ethereum --token 0x… --address 0x…
chainlab analysis token-balances  --chain ethereum --token 0x…
chainlab analysis nft             --chain ethereum --token 0x… --token-id 1
```

The same numbers are on the local API:

```
GET /api/analysis/ethereum/tokens
GET /api/analysis/ethereum/token-transfers?token=0x…&address=0x…
GET /api/analysis/ethereum/token-balances?token=0x…
GET /api/analysis/ethereum/nft?token=0x…&token_id=1
```

Balances are summed in Python from the transfer rows, so wei-scale totals stay
exact instead of overflowing a SQLite integer. `v_nft_owners` is the newest
ERC-721 transfer per token id, which is what "who owns it" means in an index
that has only seen events.

## SPL, and what is not there

Solana's `jsonParsed` encoding hands over the token program's instructions
already decoded, so the adapter reads `transfer` and `transferChecked` from a
block's instructions and its inner instructions.

Two honest limits:

- A bare `transfer` instruction carries no mint, only the token accounts. The
  mint would need one extra account lookup per instruction. Those movements are
  skipped rather than filed under an empty address; `transferChecked` (what
  most clients send) carries the mint and is indexed.
- Metaplex metadata (name, symbol, image) lives in a separate account owned by
  the Metaplex program, found through a program-derived address. This adapter
  does not derive it, so an SPL NFT shows its mint, decimals and supply and no
  name. Fetching it is a documented gap, not an accident.

No validator ran on the machine this was built on (1 GB of RAM), so the Solana
token tests use the documented `jsonParsed` shapes. `tests/test_tokens.py` says
so at the top, and `docs/verification.md` repeats it.

## Reorgs

Token rows hang off transactions, so the reorg repair takes them with it:
`_delete_from` removes `token_transfers` rows for every orphaned transaction.
A batch that existed on the abandoned chain disappears with its block, which is
the only honest thing an index can do.
