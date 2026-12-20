# Example contracts: tokens, NFTs and a marketplace

Five small Solidity contracts, written to be read, and the scripts that deploy,
verify and drive them on a local devnet.

**These are unaudited teaching contracts. They are not a product, they are not
audited, and nothing here is meant to be deployed to a mainnet by anyone.**
A bug in a contract that holds value is somebody else's money, and these have
not had the review that would make them safe to hold any. If you want to launch
something real, the contracts are the smallest part of the work: you need an
independent audit of the code you will actually deploy, a legal review of what
the token or NFT promises and who may buy it, and a decision about where the
metadata lives. None of that exists here.

This project does not deploy these to a mainnet, does not run a mainnet node,
and does not offer anything for sale. The marketplace here moves tokens between
devnet accounts whose private keys are printed in the Foundry documentation,
which is the opposite of a shop.

## What is here

| Contract | Standard | What it does |
| --- | --- | --- |
| `ChainlabToken.sol` | ERC-20 | Fixed cap set at deployment, owner-only mint, `transfer` / `approve` / `transferFrom` |
| `ChainlabNFT.sol` | ERC-721 + ERC-2981 | Supply cap ("sold out"), `tokenURI` = baseURI + id, 5%-style royalty in basis points, receiver hook |
| `ChainlabMultiToken.sol` | ERC-1155 | Many ids in one contract, per-id supply, batch mint and batch transfer, receiver hook |
| `FixedPriceSale.sol` | — | One price, seller deposits the token, buyer pays exactly, seller can take it back |
| `SimpleMarketplace.sol` | — | List an ERC-721 at a price, buy it, cancel; EIP-2981 royalty and a capped fee come out of the price |

Deliberate omissions, so the code stays short enough to check by eye: no
upgradeability, no proxies, no permit signatures, no auctions, no offers, no
on-chain metadata storage, no access-control library. OpenZeppelin is not used
and not vendored: every line is here, and every line is unvetted.

The order of operations in `SimpleMarketplace.buy` is the part worth reading.
The listing is deleted before any external call, a lock refuses re-entry, the
royalty is asked of the NFT contract and capped at the price, and each payment
is checked. That is the standard defence against a re-entrant token, and it is
still not an audit.

## Compile

```bash
forge build --root contracts          # solc 0.8.24, optimizer on, no dependencies
python scripts/compile_contracts.py   # copies abi + bytecode into contracts/artifacts/
```

`chainlab contracts build --dir contracts` does the same thing through the
toolkit. chainlab does not compile Solidity itself: solc is a large compiler
with its own release cadence, and Foundry is the free tool that already wraps
it.

## Deploy, drive, verify

```bash
anvil --port 8545 --chain-id 31337 &

python scripts/devnet_lifecycle.py    # deploys all five, runs the whole flow, checks every step
python scripts/verify_contracts.py    # compares the deployed code with the artifacts
```

`devnet_lifecycle.py` is the test: 51 checks against a real node, and it fails
loudly rather than printing a happy summary. It covers:

- **ERC-20**: mint, transfer, approve, `transferFrom`; reverts for balance too
  low, cap exceeded, mint by a non-owner.
- **ERC-721**: mint to the cap, `tokenURI`, `royaltyInfo`, `supportsInterface`;
  reverts for sold out, wrong owner, unapproved spender.
- **ERC-1155**: batch mint, single and batch transfer, `balanceOfBatch`;
  reverts for balance too low and per-id supply exhausted.
- **Fixed price sale**: list, buy for the exact price, cancel; reverts for a
  token that already sold, a lister who is not the seller, too little paid, and
  a sale that was never approved.
- **Marketplace**: list, buy, cancel; the creator's royalty, the platform fee
  and the seller's proceeds are each checked to the wei against balance
  deltas, the `Purchased` event is decoded and checked, and the failure paths
  (wrong owner, price zero, unlisted token, underpayment, cancelling somebody
  else's listing) are each asserted with the revert string.
- **One real failed transaction**, mined with status 0, not just a simulated
  revert.
- **The index**: the run then indexes the devnet and checks that the ERC-20,
  ERC-721 and ERC-1155 transfers are in the local index with the right
  standard, that NFT ownership matches the chain, that balances sum exactly,
  and that an ERC-1155 batch became one row per id.

The keys it uses are anvil's own published development keys. They are public
knowledge by design and must never hold anything on a real network.

## What "verified" means here

`verify_contracts.py` checks three things and says plainly what it does not:

1. the address holds code;
2. that code is the artifact's runtime bytecode, with the immutable slots the
   constructor wrote masked out at the offsets the compiler recorded;
3. the constructor's work is visible in the contract's own getters (name,
   symbol, cap, owner, fee, price, royalty).

It is **not** source verification the way a block explorer does it. It proves
the deployed code is that artifact's code, not that the artifact came from the
source in this directory. A reproducible build would close that gap; this does
not, and the output says so.

## The honest limits

- No audit. No formal verification. No fuzzing beyond the flow above.
- The contracts were deployed and driven on an anvil devnet only.
- `FixedPriceSale` holds the token while it is listed, so the seller loses
  custody until the sale ends; a real marketplace usually does not.
- `SimpleMarketplace` pays royalties by asking the NFT contract, which means a
  collection that lies about its royalty gets its number capped, not audited.
- Metadata is a base URI plus the id. Nothing pins anything for you, and a
  `tokenURI` that points at a server can change under the token's feet.
- The marketplace takes the exact price: no bidding, no partial fills, no
  refunds for overpayment.
