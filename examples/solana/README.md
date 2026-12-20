# A Solana program, deployed and invoked on localnet

Solana has programs, not EVM contracts. This example is deliberately tiny: it
adds two numbers from the instruction data and writes the sum into an account
you pass. The point is the flow, not the arithmetic.

## Build

```bash
cargo build-sbf          # from the Solana CLI toolchain, free software
```

`cargo build-sbf` produces `target/deploy/chainlab_example.so`.

This was **not built on the machine chainlab was developed on**: there is no
Rust or Solana toolchain there. The program is short enough to read in full,
and the deploy/invoke steps below are the standard ones from the Solana
documentation.

## Deploy to a local validator

```bash
solana-test-validator --reset --quiet &
solana config set --url http://127.0.0.1:8899
solana-keygen new --no-bip39-passphrase -o /tmp/chainlab-program.json --force
solana program deploy target/deploy/chainlab_example.so \
  --program-id /tmp/chainlab-program.json \
  --url http://127.0.0.1:8899
```

Note the program id it prints.

## Invoke through chainlab

The instruction data is two little-endian u64 values, so `7 + 35` is
`07000000000000003500000000000000`:

```bash
chainlab call --chain solana \
  --to <program id> \
  --data 07000000000000003500000000000000
```

`chainlab call` compiles a message with the program as the instruction target,
simulates it against your validator with signature verification off, and
returns the program logs and return data. Nothing is sent and no account is
changed.

To send it for real, build the instruction with
`chainlab.tx.sol_tx.Instruction`, sign with `sol_tx.sign_message` using a
development key, and hand the base64 to `SolanaAdapter.broadcast_transaction`.
The account you pass must exist and be writable, which is the same rule a
Solana program always has.
