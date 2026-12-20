# Local API

`chainlab serve` binds to `127.0.0.1:8080` by default. It speaks JSON over
HTTP, has no authentication (it is loopback-only), and every response comes
from your nodes or your local index.

## Routes

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/` | the dashboard |
| GET | `/api/version` | version and mode |
| GET | `/api/chains` | every chain, its endpoint and its status |
| GET | `/api/chains/{chain}/status` | height, chain id, version |
| GET | `/api/chains/{chain}/capabilities` | what this chain can do, in words |
| GET | `/api/chains/{chain}/balance?address=` | balance, raw and formatted |
| GET | `/api/chains/{chain}/block/{height or hash}` | block |
| GET | `/api/chains/{chain}/tx/{txid}` | transaction |
| GET | `/api/chains/{chain}/history?address=&limit=` | address history where the node has an index |
| GET | `/api/chains/{chain}/call?to=&data=` | read-only contract or program call |
| GET | `/api/chains/{chain}/logs?address=&from=&to=` | contract logs |
| GET | `/api/index/{chain}` | what the local index holds |
| POST | `/api/index/{chain}?limit=` | index new blocks from the node |
| GET | `/api/analysis/{chain}/overview` | index overview |
| GET | `/api/analysis/{chain}/address/{address}` | activity, sent and received |
| GET | `/api/analysis/{chain}/balance-history/{address}` | balance snapshots |
| GET | `/api/analysis/{chain}/tx-counts` | transactions per day |
| GET | `/api/analysis/{chain}/tokens?token=` | ERC-20 style transfer summary |
| GET | `/api/analysis/{chain}/events?address=&topic0=` | contract events |
| GET | `/api/analysis/{chain}/top` | most active addresses in the index |

## Status codes

| Code | Meaning |
| --- | --- |
| 200 | fine |
| 400 | a missing or malformed parameter |
| 403 | the endpoint policy refused something |
| 404 | no such route, chain or object |
| 409 | the chain cannot do this; the message says why |
| 503 | the node is unreachable or returned an error |

A 409 is a feature. Asking Bitcoin for address history returns "history comes
from the local indexer" rather than an empty list that would look like "this
address has no transactions".

## Examples

```bash
curl -s http://127.0.0.1:8080/api/chains | jq '.chains[] | {chain, reachable}'
curl -s 'http://127.0.0.1:8080/api/chains/ethereum/balance?address=0xf39F...' | jq
curl -s 'http://127.0.0.1:8080/api/analysis/ethereum/address/0x...' | jq .indexed_activity
curl -s -X POST 'http://127.0.0.1:8080/api/index/ethereum?limit=25' | jq .blocks
```

## The dashboard

Three static files, no build step, no CDN, no external font, no telemetry. It
polls `/api/chains` every fifteen seconds and does everything else on demand.
It works on a machine with no internet, because there is nothing to fetch.
