"""The chainlab command line.

Every command that reads a chain goes through an adapter, so it obeys the same
rule as the library: only nodes you run. `chainlab selftest` needs no node at
all and checks the crypto against published vectors.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from chainlab import __version__
from chainlab.adapters import create_adapter
from chainlab.chains import CHAIN_SPECS
from chainlab.config import load_config, write_example_config
from chainlab.errors import ChainlabError, PolicyError, SigningError
from chainlab.indexer import Database, Indexer
from chainlab.indexer import analysis as analytics
from chainlab.units import format_units


def _print_table(rows: list[dict[str, Any]]) -> None:
    columns = [key for key, value in rows[0].items() if not isinstance(value, (dict, list))]
    widths = {
        column: max(len(column), *(len(str(row.get(column, ""))) for row in rows)) for column in columns
    }
    print("  ".join(column.ljust(widths[column]) for column in columns))
    for row in rows:
        print("  ".join(str(row.get(column, "")).ljust(widths[column]) for column in columns))


def _print(payload: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, default=str))
        return
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        _print_table(payload)
        return
    if isinstance(payload, dict):
        for key, value in payload.items():
            if isinstance(value, (dict, list)):
                print(f"{key}:")
                print(json.dumps(value, indent=2, default=str))
            else:
                print(f"{key}: {value}")
        return
    print(json.dumps(payload, indent=2, default=str))


def _adapter(args: argparse.Namespace) -> Any:
    config = load_config(getattr(args, "config", None))
    return create_adapter(args.chain, config.chain(args.chain))


def _db(args: argparse.Namespace) -> Database:
    config = load_config(getattr(args, "config", None))
    return Database(config.database)


def cmd_chains(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    rows = []
    for key, spec in CHAIN_SPECS.items():
        chain_config = config.chain(key)
        rows.append(
            {
                "chain": key,
                "name": spec.name,
                "kind": spec.kind,
                "network": spec.network,
                "symbol": spec.symbol,
                "endpoint": chain_config.endpoint,
                "notes": spec.notes,
            }
        )
    _print({"chains": rows} if args.json else rows, args.json)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    chains = [args.chain] if args.chain else list(CHAIN_SPECS)
    payload = []
    for chain in chains:
        try:
            adapter = create_adapter(chain, config.chain(chain))
            payload.append({"chain": chain, "reachable": True, "status": adapter.status()})
        except ChainlabError as exc:
            payload.append({"chain": chain, "reachable": False, "error": str(exc)})
    _print({"chains": payload} if args.json else payload, args.json)
    return 0


def cmd_balance(args: argparse.Namespace) -> int:
    adapter = _adapter(args)
    balance = adapter.get_balance(args.address)
    payload = {
        **balance.as_dict(),
        "formatted": format_units(balance.amount, adapter.spec.decimals),
    }
    _print(payload, args.json)
    return 0


def cmd_block(args: argparse.Namespace) -> int:
    adapter = _adapter(args)
    block = adapter.get_block(int(args.height) if args.height.isdigit() else args.height)
    _print(block.as_dict(), args.json)
    return 0


def cmd_tx(args: argparse.Namespace) -> int:
    adapter = _adapter(args)
    transaction = adapter.get_transaction(args.txid)
    payload = {
        **transaction.as_dict(),
        "formatted": format_units(transaction.value, adapter.spec.decimals),
    }
    _print(payload, args.json)
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    adapter = _adapter(args)
    entries = adapter.get_history(args.address, limit=args.limit)
    _print(
        {"chain": args.chain, "address": args.address, "history": [e.as_dict() for e in entries]},
        args.json,
    )
    return 0


def cmd_call(args: argparse.Namespace) -> int:
    adapter = _adapter(args)
    result = adapter.call_readonly(args.to, args.data)
    _print(result.as_dict(), args.json)
    return 0


def cmd_script(args: argparse.Namespace) -> int:
    args.chain = "bitcoin"
    adapter = _adapter(args)
    result = adapter.call_readonly(args.target)
    _print(result.as_dict(), args.json)
    return 0


def cmd_keys(args: argparse.Namespace) -> int:
    from chainlab.crypto import keys as devkeys

    if args.action == "generate":
        key = devkeys.generate(args.kind, network=args.network)
    else:
        key = devkeys.from_secret(args.kind, args.secret, network=args.network)
    payload = key.as_dict(include_secret=not args.no_secret)
    if args.wif and args.kind == "bitcoin":
        payload["wif"] = devkeys.wif_encode(int.from_bytes(key.secret, "big"), network=args.network)
    _print(payload, args.json)
    if not args.json:
        print(f"\nwarning: {key.warning}")
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    db = _db(args)
    try:
        if args.action == "status":
            _print(analytics.index_overview(db, args.chain), args.json)
            return 0
        if args.action == "reorgs":
            _print({"chain": args.chain, "reorgs": Indexer(db, _adapter(args)).reorgs()}, args.json)
            return 0
        adapter = _adapter(args)
        indexer = Indexer(db, adapter)
        if args.action == "snapshot":
            _print(indexer.snapshot(args.address), args.json)
            return 0
        report = indexer.index_range(
            start=int(args.start) if args.start is not None else None,
            end=int(args.end) if args.end is not None else None,
            limit=args.limit,
            progress=None
            if args.json
            else (lambda r: print(f"indexed block {r.from_height}", file=sys.stderr)),
        )
        if args.address:
            indexer.snapshot(args.address)
        if not args.json and report.reorgs:
            print(f"corrected {report.reorgs} reorg(s) at the tip before indexing", file=sys.stderr)
        _print(report.as_dict(), args.json)
        return 0
    finally:
        db.close()


def cmd_analysis(args: argparse.Namespace) -> int:
    db = _db(args)
    try:
        if args.topic == "address":
            payload = analytics.address_summary(db, args.chain, args.address)
        elif args.topic == "balance-history":
            payload = {"snapshots": analytics.balance_history(db, args.chain, args.address)}
        elif args.topic == "tx-counts":
            payload = {"days": analytics.transaction_counts(db, args.chain)}
        elif args.topic == "tokens":
            payload = analytics.token_transfer_summary(db, args.chain, args.token)
            payload["registry"] = analytics.token_registry(db, args.chain)
        elif args.topic == "token-transfers":
            payload = {
                "transfers": analytics.token_transfers(
                    db,
                    args.chain,
                    token=args.token,
                    address=args.address,
                    token_id=args.token_id,
                    limit=args.limit,
                )
            }
        elif args.topic == "token-balances":
            if not args.token:
                raise SystemExit("token-balances needs --token")
            payload = analytics.token_balances(db, args.chain, args.token, limit=args.limit)
        elif args.topic == "nft":
            if not args.token:
                raise SystemExit("nft needs --token (the collection contract)")
            payload = analytics.nft_owners(db, args.chain, args.token, token_id=args.token_id)
        elif args.topic == "events":
            payload = {
                "events": analytics.contract_events(db, args.chain, address=args.address, topic0=args.topic0)
            }
        elif args.topic == "top":
            payload = {"addresses": analytics.top_addresses(db, args.chain)}
        else:
            payload = analytics.index_overview(db, args.chain)
        _print(payload, args.json)
        return 0
    finally:
        db.close()


def cmd_contracts(args: argparse.Namespace) -> int:
    from chainlab.contracts import evm as contracts

    if args.action == "build":
        _print(contracts.build_with_forge(args.dir), args.json)
        return 0
    raise SystemExit(f"unknown contracts action {args.action}")


def cmd_serve(args: argparse.Namespace) -> int:
    from chainlab.api import serve

    serve(host=args.host, port=args.port)
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    from chainlab.selftest import run_selftest

    results = run_selftest()
    failed = [result for result in results if not result.ok]
    if args.json:
        _print({"checks": [result.__dict__ for result in results], "failed": len(failed)}, True)
    else:
        for result in results:
            print(f"{'ok  ' if result.ok else 'FAIL'} {result.name} ({result.source})")
        print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


def cmd_doctor(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    rows = []
    for key in CHAIN_SPECS:
        chain_config = config.chain(key)
        entry: dict[str, Any] = {
            "chain": key,
            "endpoint": chain_config.endpoint,
            "policy": "ok",
            "reachable": False,
        }
        try:
            adapter = create_adapter(key, chain_config)
            entry["height"] = adapter.get_block_height()
            entry["reachable"] = True
        except PolicyError as exc:
            entry["policy"] = str(exc)
        except ChainlabError as exc:
            entry["error"] = str(exc)
        rows.append(entry)
    _print({"chains": rows} if args.json else rows, args.json)
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    path = write_example_config(args.path)
    print(f"wrote {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chainlab",
        description="Self-hosted multi-chain interaction and analysis over your own nodes.",
    )
    parser.add_argument("--version", action="version", version=f"chainlab {__version__}")
    parser.add_argument("--config", help="path to chainlab.json (default: ./chainlab.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    def with_json(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--json", action="store_true", help="print JSON instead of text")
        return p

    with_json(sub.add_parser("chains", help="list configured chains and endpoints")).set_defaults(
        func=cmd_chains
    )

    status = with_json(sub.add_parser("status", help="ask each node for its height"))
    status.add_argument("--chain")
    status.set_defaults(func=cmd_status)

    balance = with_json(sub.add_parser("balance", help="balance of an address"))
    balance.add_argument("--chain", required=True)
    balance.add_argument("--address", required=True)
    balance.set_defaults(func=cmd_balance)

    block = with_json(sub.add_parser("block", help="block by height or hash"))
    block.add_argument("--chain", required=True)
    block.add_argument("--height", required=True)
    block.set_defaults(func=cmd_block)

    tx = with_json(sub.add_parser("tx", help="transaction by id"))
    tx.add_argument("--chain", required=True)
    tx.add_argument("--txid", required=True)
    tx.set_defaults(func=cmd_tx)

    history = with_json(sub.add_parser("history", help="address history where the node keeps an index"))
    history.add_argument("--chain", required=True)
    history.add_argument("--address", required=True)
    history.add_argument("--limit", type=int, default=25)
    history.set_defaults(func=cmd_history)

    call = with_json(sub.add_parser("call", help="read-only contract or program call"))
    call.add_argument("--chain", required=True)
    call.add_argument("--to", required=True)
    call.add_argument("--data", default="")
    call.set_defaults(func=cmd_call)

    script = with_json(sub.add_parser("script", help="read a Bitcoin script or address"))
    script.add_argument("--target", required=True)
    script.set_defaults(func=cmd_script)

    keys = with_json(sub.add_parser("keys", help="generate or inspect development keys"))
    keys.add_argument("action", choices=["generate", "address"])
    keys.add_argument("--kind", required=True, choices=["evm", "bitcoin", "solana"])
    keys.add_argument("--secret")
    keys.add_argument("--network", default="regtest", choices=["regtest", "testnet", "mainnet"])
    keys.add_argument("--wif", action="store_true", help="also print the Bitcoin WIF")
    keys.add_argument("--no-secret", action="store_true", help="do not print the secret")
    keys.set_defaults(func=cmd_keys)

    index = with_json(sub.add_parser("index", help="index blocks into the local database"))
    index.add_argument("action", choices=["run", "status", "reorgs", "snapshot"])
    index.add_argument("--chain", required=True)
    index.add_argument("--start")
    index.add_argument("--end")
    index.add_argument("--limit", type=int)
    index.add_argument("--address", help="address to snapshot after indexing")
    index.set_defaults(func=cmd_index)

    analysis = with_json(sub.add_parser("analysis", help="query the local index"))
    analysis.add_argument(
        "topic",
        choices=[
            "overview",
            "address",
            "balance-history",
            "tx-counts",
            "tokens",
            "token-transfers",
            "token-balances",
            "nft",
            "events",
            "top",
        ],
    )
    analysis.add_argument("--chain", required=True)
    analysis.add_argument("--address")
    analysis.add_argument("--token")
    analysis.add_argument("--token-id", dest="token_id")
    analysis.add_argument("--limit", type=int, default=50)
    analysis.add_argument("--topic0")
    analysis.set_defaults(func=cmd_analysis)

    contracts_cmd = with_json(
        sub.add_parser("contracts", help="compile contracts with the toolchain you installed")
    )
    contracts_cmd.add_argument("action", choices=["build"])
    contracts_cmd.add_argument("--dir", default="examples/contracts")
    contracts_cmd.set_defaults(func=cmd_contracts)

    serve = sub.add_parser("serve", help="serve the local API and dashboard")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    serve.set_defaults(func=cmd_serve)

    with_json(
        sub.add_parser("selftest", help="check the crypto against published vectors, offline")
    ).set_defaults(func=cmd_selftest)

    with_json(sub.add_parser("doctor", help="check each endpoint and the endpoint policy")).set_defaults(
        func=cmd_doctor
    )

    config = sub.add_parser("config", help="write an example config file")
    config.add_argument("--path", default="chainlab.json")
    config.set_defaults(func=cmd_config)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except PolicyError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 3
    except SigningError as exc:
        print(f"signing refused: {exc}", file=sys.stderr)
        return 4
    except ChainlabError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
