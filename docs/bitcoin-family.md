# The Bitcoin family

Litecoin and Dogecoin run the same node software family as Bitcoin Core: the
same JSON-RPC surface (`getblockcount`, `getblock`, `getrawtransaction`,
`scantxoutset`, `sendrawtransaction`), the same UTXO model, the same script
language for the parts this project uses. What differs is parameters, and
parameters are configuration:

| | Bitcoin | Litecoin | Dogecoin |
| --- | --- | --- | --- |
| p2pkh version | `0x00` (`1…`) | `0x30` (`L…`) | `0x1E` (`D…`) |
| p2sh version | `0x05` (`3…`) | `0x32` (`M…`) and `0x05` (`3…`) | `0x16` (`9…`/`A…`) |
| bech32 prefix | `bc` / `tb` / `bcrt` | `ltc` / `tltc` / `rltc` | none: no segwit |
| block time | 10 min | 2.5 min | 1 min |
| decimals | 8 | 8 | 8 |

Declare one in `chainlab.json`:

```json
{
  "chains": {"litecoin-regtest": {"endpoint": "http://127.0.0.1:19443",
                                  "username": "dev", "password": "dev"}},
  "chain_specs": [
    {"key": "litecoin-regtest", "kind": "bitcoin", "name": "Litecoin regtest",
     "symbol": "LTC", "network": "regtest",
     "default_endpoint": "http://127.0.0.1:19443", "decimals": 8,
     "finality_depth": 6,
     "address_versions": {"p2pkh": 111, "p2sh": 196}, "bech32_hrp": "rltc"}
  ]
}
```

A `kind: "bitcoin"` entry without `address_versions` is refused at load time,
because an address you cannot decode is worse than an error.

## What the adapter does with the parameters

- `chainlab script <address>` decodes it with that chain's version bytes and
  prefix, and prints the scriptPubKey.
- `chainlab balance --chain litecoin --address L…` builds the right script for
  `scantxoutset`.
- The indexer records output addresses with the chain's parameters, so a
  Litecoin index contains `L…` addresses, not Bitcoin ones.
- `chainlab keys new --kind bitcoin --network mainnet` derives P2WPKH addresses
  with the chain's own prefix.

## What was tested, and what was not

Tested (`tests/test_bitcoin_family.py`): address construction and decoding for
Litecoin p2pkh, both Litecoin p2sh versions and Litecoin segwit; Dogecoin p2pkh;
refusal of a Bitcoin address on the other two chains; refusal of a segwit
address on Dogecoin; the adapter resolving a spec's parameters and using them
for a balance lookup; the same key producing `bc1…` on Bitcoin and `ltc1…` on
Litecoin.

**Not tested: a live litecoind or dogecoind.** Neither binary is on the machine
this was built on, and no recorded response came from either. The version bytes
come from each project's `chainparams`, and the codec is the same one that was
proven against a real `bitcoind` regtest. If you run `litecoind -regtest`, the
adapter will talk to it; this document does not claim that was done.

Two real differences to know about, neither handled specially:

- **Dogecoin has no segwit**, so there are no bech32 addresses and no P2WPKH
  spends. `chainlab keys` would hand you a `bc1…` address for a Bitcoin key; on
  Dogecoin use a p2pkh address instead.
- **Litecoin's MWEB extension blocks** are not modelled: the indexer sees the
  base chain, which is what a plain node's RPC returns.
