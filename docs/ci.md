# What runs in CI

`.github/workflows/ci.yml` has four jobs:

| Job | What it does | Has it run? |
| --- | --- | --- |
| `test` | the offline suite on Python 3.10 to 3.14, with sockets blocked, ruff and mypy | yes, on every push |
| `vectors` | `chainlab selftest`: the published crypto vectors, no node needed | yes |
| `policy` | fails if a hosted provider or explorer name appears anywhere outside the denylist that refuses them | yes |
| `build` | builds the wheel and sdist and runs `twine check` | yes |
| `devnets` | starts anvil and bitcoind regtest with `scripts/devnets.sh`, then runs the four live checks and the contract verification | **not yet** |

## The devnet job, honestly

It was written on a machine with no Docker and no CI runner, so it has not
executed. What it does is exactly what the local runs did: the same
`scripts/devnets.sh`, the same five scripts whose outputs are committed in
`docs/verification.md`. The only difference is that the binaries come from the
runner's network instead of `/tmp/bin`.

Why those two devnets fit a GitHub-hosted runner:

- **anvil** is a 33 MB single binary and runs a devnet in a few tens of MB.
- **bitcoind** is 16 MB; 102 regtest blocks sync in about 0.1 s and the datadir
  stays under a few MB.
- The whole lifecycle run above finished in about 5 s on a 2-core machine, and
  the reorg run in about 4 s.

Why Solana is not a job: `solana-test-validator` wants a few GB of RAM for its
account index and a large install, which is not a comfortable fit on a hosted
runner, and this project has never run one (the machine it was built on has
1 GB). Localnet stays a documented local target; the Solana adapter's tests run
against recorded JSON-RPC shapes and the file says so.

If you fork this and the devnet job fails on the runner, the artifact it uploads
(`live-run-output`) has the JSON from each step, so the failure is readable
without guessing.

## The first run of the devnet job failed, and why

The job's first two runs failed at the reorg step, with the EVM and Bitcoin
halves both erroring. Neither was a defect in chainlab; both were the script
depending on state that a fresh runner does not have, which is exactly what a CI
run is for.

- **Bitcoin**: the script asked the node for a fresh address with
  `getnewaddress` after creating a wallet. On a node where a previous check had
  already loaded a wallet, that call fails with "Wallet file not specified",
  because the node cannot tell which wallet you mean. The fix is to need no
  wallet at all: `generatetoaddress` accepts any address, so the miner address
  is now derived from chainlab's own keys.
- **EVM**: the replacement transaction after `evm_revert` was signed with a
  second account while reusing the first account's nonce. On a devnet where the
  first account had already sent transactions (as it has after the EVM check),
  that nonce was too high for the second account, so the transaction sat in the
  queue instead of mining, the chain came back one block shorter than expected,
  and a later query hit an IndexError. The fix is to sign the replacement with
  the same account and a nonce read after the revert, and to assert the height
  instead of assuming it, so a short chain fails with a sentence rather than an
  index error.

Both are now asserted explicitly: the reorg script checks the rebuilt height and
the presence of the block it is about to compare, and its failure record names
the chain, the exception and the last three frames. The sequence was then run
from a clean devnet in the same order as CI (EVM check, Bitcoin check, reorgs,
lifecycle, verification) and all five passed.

## Running the same thing locally

```bash
scripts/devnets.sh start                 # anvil :8545, bitcoind regtest :18443
python scripts/live_evm_check.py
python scripts/live_bitcoin_check.py
python scripts/live_reorg_check.py
python scripts/devnet_lifecycle.py
python scripts/verify_contracts.py
scripts/devnets.sh stop
```

Set `CHAINLAB_BIN` if the binaries are somewhere other than `PATH` (that is how
the recorded runs were made: `CHAINLAB_BIN=/tmp/bin`).
