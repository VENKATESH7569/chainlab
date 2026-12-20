# Chains are configuration

A chain is data: a kind of node software, a chain id, a symbol, a decimal
count, a finality depth and an endpoint you run. The adapter is chosen by
`kind`, so adding Polygon, Arbitrum, Base, Optimism, Litecoin or your own fork
is a config entry, not a patch. `tests/test_chain_config.py` holds that line: it
declares a chain in JSON only and asserts that the name appears nowhere in
`src/`.

## The EVM family

`examples/chains.evm.json` has the four you asked for, ready to copy:

| key | chain id | node software | finality depth used |
| --- | --- | --- | --- |
| `polygon` | 137 | bor/heimdall (or any EVM endpoint for reads) | 128 |
| `arbitrum` | 42161 | nitro | 64 |
| `base` | 8453 | op-stack (op-geth) | 64 |
| `optimism` | 10 | op-geth | 64 |

Those depths are conservative documentation, not measurements: they are how
many blocks the indexer keeps re-checkable before it treats a block as settled.
An L2 also has an L1 posting delay behind it, which this number does not model.
If you know better for your chain, put your own number in.

```json
{
  "chains": {"polygon": {"endpoint": "http://127.0.0.1:8547"}},
  "chain_specs": [
    {"key": "polygon", "kind": "evm", "name": "Polygon PoS", "symbol": "POL",
     "network": "mainnet", "default_endpoint": "http://127.0.0.1:8547",
     "decimals": 18, "chain_id": 137, "finality_depth": 128}
  ]
}
```

```bash
chainlab chains                      # the list, including yours
chainlab status --chain polygon      # asks your node for its height
chainlab index run --chain polygon   # indexes into the same local database
```

An entry with a built-in key replaces it, which is how you point `ethereum` at
a second devnet without editing code.

## What a config entry cannot do

- It cannot point chainlab at a hosted RPC provider. `rpc.py` refuses known
  providers and explorers by name and refuses non-local endpoints unless you
  set `allow_nonlocal`, and that check runs on the URL, not on the chain name.
- It cannot invent a new `kind`. The three kinds are `evm`, `bitcoin` and
  `solana`, because each one is a different node API; anything else is refused
  with the list of what exists.
- It cannot make an adapter do something the node API does not offer. An EVM
  node keeps no address index, so history still comes from the local indexer.

## Bitcoin-family chains

`kind: "bitcoin"` is the same adapter as Bitcoin: the node speaks Bitcoin Core's
RPC. Litecoin and Dogecoin are declared the same way, with their own port,
symbol and finality depth. Address handling differences are recorded in
`docs/bitcoin-family.md`.

## Adding a genuinely different chain

Cosmos and Cardano are not configuration: their nodes expose different APIs, so
each needs an adapter implementing the same interface. `docs/cosmos-cardano.md`
says what exists, what was tested against a real node and what was not.
