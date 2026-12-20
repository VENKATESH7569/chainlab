# Security

## What this project promises, and what it does not

chainlab signs transactions locally and never transmits a private key. That is
the strong part.

The weak parts are worth stating plainly:

- **The cryptography is not constant time.** secp256k1 and ed25519 are pure
  Python, checked against published vectors, and not hardened against timing
  side channels. Do not sign high-value mainnet transactions with this code.
- **Keys are development keys.** `chainlab keys generate` exists for devnets.
  The warning travels with every key.
- **The API has no authentication.** It binds to `127.0.0.1` by default. If you
  expose it, put authentication in front of it yourself.
- **The indexer trusts your node.** It is not a consensus system.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting: the **Security** tab of this
repository, then **Report a vulnerability**. If that button is not shown, email
**iamsimoka@gmail.com** with the subject `[security] chainlab`. Please do not open a
public issue for a vulnerability that could cost someone funds.

The [shared security policy](https://github.com/simomistralii/.github/blob/main/SECURITY.md) says what happens next.

Include: what you ran, what happened, what you expected, and the version
(`chainlab --version`). If it involves a transaction, include the raw bytes and
the chain, never a private key.

## What counts as a vulnerability here

- A signature, transaction encoding or address validation that accepts
  something invalid, or rejects something valid.
- A way to make chainlab contact a host that is not the configured endpoint,
  including through a redirect, a descriptor, or a config value.
- A path traversal or injection in the local API.
- A dependency that is not free software, or that phones home.

## What does not

- "It does not support mainnet out of the box." That is the design.
- "It is slower than a hosted indexer." Also the design.
- "The API is unauthenticated on localhost." Documented above.
