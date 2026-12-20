# Contributing

Thanks for looking. This project has one rule that matters more than style:
**no explorers, no hosted RPC providers, no paid services.** A change that
adds one will be declined, however convenient it looks.

## What is welcome

- Bug fixes, especially in the transaction encoders and the address validators.
- A new EVM chain, as a config entry rather than code, if it speaks plain
  JSON-RPC.
- A new chain adapter (a new `kind`), if it follows the interface in
  `adapters/base.py` and its capabilities are honest about what a node of that
  chain cannot answer.
- Tests against published vectors. If you fix a signing bug, the test that
  proves it should cite the specification it comes from.
- Documentation that corrects something wrong, including in this file.

## What will be declined

- Any client for an explorer, a hosted RPC provider, a price API, or a paid
  indexer.
- Any runtime dependency. The package has none on purpose: it is auditable in
  an afternoon.
- Anything that sends a private key anywhere, or that stores one.
- Claims in the README that the code does not support. If it was not run, say
  it was not run.

## Before you open a pull request

```bash
pip install -e ".[dev]"
python -m pytest          # the suite blocks sockets; it must stay offline
ruff check src tests scripts
mypy
python -m chainlab selftest
```

All four must pass. If you added a crypto or encoding path, add its published
vector to `src/chainlab/selftest.py` so `chainlab selftest` covers it.

## Adding an EVM chain

Add an entry to `CHAIN_SPECS` in `src/chainlab/chains.py` with a local default
endpoint, then point your config at it. No new adapter is needed: the EVM
adapter reads the chain id from the node.

## Adding a chain of a new kind

Implement `ChainAdapter` from `adapters/base.py`. Declare capabilities in words
rather than returning empty results for things the chain cannot do. Add a
recorded-response fixture under `tests/fixtures/<chain>/` and a test module
that replays it, so CI stays offline.

## Commit messages

Say what changed and why, in the imperative. If a change has a limitation, put
the limitation in the message; that is the part that gets forgotten.

## Licence

By contributing you agree your work is MIT licensed, like the project.
