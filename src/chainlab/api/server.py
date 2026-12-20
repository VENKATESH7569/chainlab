"""A small REST API and the dashboard, from the standard library.

Routing is a pure function (:meth:`ApiApp.handle`), so the tests exercise every
endpoint without opening a socket. The HTTP layer is a thin wrapper that turns
that function's answer into JSON.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import urllib.parse
from collections.abc import Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol

from chainlab import __version__
from chainlab.adapters import create_adapter
from chainlab.adapters.base import ChainAdapter
from chainlab.config import Config, load_config
from chainlab.errors import (
    CapabilityError,
    ChainlabError,
    ConfigError,
    PolicyError,
    RpcError,
    TransportError,
    ValidationError,
)
from chainlab.indexer import Database, Indexer
from chainlab.indexer import analysis as analytics
from chainlab.models import parse_block_id
from chainlab.units import format_units

WEB_ROOT = Path(__file__).with_name("web")


class HttpApp(Protocol):
    """What the HTTP layer needs from an application.

    chainlab's own :class:`ApiApp` implements it; so does an application built
    on chainlab that serves its own routes and front end through the same
    hardened server.
    """

    def handle(
        self, method: str, path: str, query: Mapping[str, Sequence[str]] | None = None
    ) -> tuple[int, Any]: ...


class ApiError(Exception):
    def __init__(self, status: int, message: str, kind: str = "error") -> None:
        self.status = status
        self.message = message
        self.kind = kind
        super().__init__(message)


class ApiApp:
    """Routes requests to adapters and the local index."""

    def __init__(
        self, config: Config | None = None, *, adapters: Mapping[str, ChainAdapter] | None = None
    ) -> None:
        self.config = config or load_config()
        self._adapters: dict[str, ChainAdapter] = dict(adapters or {})
        self._lock = threading.Lock()

    # -- resources --------------------------------------------------------
    def adapter(self, chain: str) -> ChainAdapter:
        if chain not in self.config.specs:
            raise ApiError(404, f"unknown chain {chain!r}", "not_found")
        with self._lock:
            if chain not in self._adapters:
                self._adapters[chain] = create_adapter(
                    chain, self.config.chain(chain), self.config.specs
                )
            return self._adapters[chain]

    def database(self) -> Database:
        return Database(self.config.database)

    def close(self) -> None:
        for adapter in self._adapters.values():
            adapter.close()

    # -- helpers ----------------------------------------------------------
    def _with_units(self, chain: str, amount: int) -> dict[str, Any]:
        spec = self.config.specs[chain]
        return {
            "amount": str(amount),
            "formatted": format_units(amount, spec.decimals),
            "symbol": spec.symbol,
        }

    # -- routes -----------------------------------------------------------
    def handle(
        self, method: str, path: str, query: Mapping[str, Sequence[str]] | None = None
    ) -> tuple[int, Any]:
        query = query or {}
        parts = [urllib.parse.unquote(part) for part in path.split("/") if part]
        try:
            if method == "GET" and not parts:
                return 200, ("html", (WEB_ROOT / "index.html").read_text(encoding="utf-8"))
            if parts[:1] == ["static"]:
                return 200, ("file", "/".join(parts[1:]))
            if parts[:1] != ["api"]:
                raise ApiError(404, f"no route for {path}", "not_found")
            if method not in {"GET", "POST"}:
                raise ApiError(405, "only GET and POST are supported", "method_not_allowed")
            return self._api(method, parts[1:], query)
        except ApiError as exc:
            return exc.status, {"error": {"type": exc.kind, "message": exc.message}}
        except PolicyError as exc:
            return 403, {"error": {"type": "policy", "message": str(exc)}}
        except (ValidationError, ConfigError) as exc:
            return 400, {"error": {"type": "invalid", "message": str(exc)}}
        except CapabilityError as exc:
            return 409, {"error": {"type": "not_supported", "message": str(exc)}}
        except (TransportError, RpcError) as exc:
            return 503, {"error": {"type": "node", "message": str(exc)}}
        except ChainlabError as exc:
            return 500, {"error": {"type": "chainlab", "message": str(exc)}}

    def _api(self, method: str, parts: Sequence[str], query: Mapping[str, Sequence[str]]) -> tuple[int, Any]:
        if not parts:
            raise ApiError(404, "no API route", "not_found")
        head = parts[0]

        if head == "version":
            return 200, {"version": __version__, "mode": "self-hosted only"}

        if head == "chains" and len(parts) == 1:
            payload = []
            for key, spec in self.config.specs.items():
                entry: dict[str, Any] = {
                    "chain": key,
                    "name": spec.name,
                    "kind": spec.kind,
                    "symbol": spec.symbol,
                    "network": spec.network,
                    "endpoint": self.config.chain(key).endpoint,
                }
                try:
                    entry["status"] = self.adapter(key).status()
                    entry["reachable"] = True
                except ChainlabError as exc:
                    entry["reachable"] = False
                    entry["error"] = str(exc)
                payload.append(entry)
            return 200, {"chains": payload}

        if head == "chains" and len(parts) >= 3:
            chain = parts[1]
            adapter = self.adapter(chain)
            action = parts[2]
            if action == "status":
                return 200, adapter.status()
            if action == "capabilities":
                return 200, {"chain": chain, "capabilities": adapter.capabilities()}
            if action == "balance":
                address = self._param(query, "address")
                balance = adapter.get_balance(address)
                return 200, {**balance.as_dict(), "units": self._with_units(chain, balance.amount)}
            if action == "block":
                raw = parts[3] if len(parts) > 3 else self._param(query, "height")
                return 200, adapter.get_block(self._block_id(raw)).as_dict()
            if action == "tx":
                txid = parts[3] if len(parts) > 3 else self._param(query, "txid")
                transaction = adapter.get_transaction(txid)
                return 200, {
                    **transaction.as_dict(),
                    "units": self._with_units(chain, transaction.value),
                }
            if action == "history":
                address = self._param(query, "address")
                limit = self._int(query, "limit", default=25, minimum=1, maximum=1000)
                entries = adapter.get_history(address, limit=limit)
                return 200, {
                    "chain": chain,
                    "address": address,
                    "history": [entry.as_dict() for entry in entries],
                }
            if action == "call":
                target = self._param(query, "to")
                data = self._param(query, "data", default="")
                return 200, adapter.call_readonly(target, data).as_dict()
            if action == "logs":
                logs = adapter.get_logs(
                    address=self._optional(query, "address"),
                    from_height=self._int(query, "from", default=0, minimum=0),
                    to_height=self._height_or_latest(query, "to"),
                )
                return 200, {"chain": chain, "logs": [log.__dict__ for log in logs]}
            raise ApiError(404, f"unknown chain route {action!r}", "not_found")

        if head == "analysis" and len(parts) >= 2:
            chain = parts[1]
            if chain not in self.config.specs:
                raise ApiError(404, f"unknown chain {chain!r}", "not_found")
            topic = parts[2] if len(parts) > 2 else self._param(query, "topic", default="overview")
            db = self.database()
            try:
                if topic == "address":
                    address = parts[3] if len(parts) > 3 else self._param(query, "address")
                    return 200, analytics.address_summary(db, chain, address)
                if topic == "balance-history":
                    address = parts[3] if len(parts) > 3 else self._param(query, "address")
                    return 200, {
                        "chain": chain,
                        "address": address,
                        "snapshots": analytics.balance_history(db, chain, address),
                    }
                if topic == "tx-counts":
                    return 200, {"chain": chain, "days": analytics.transaction_counts(db, chain)}
                if topic == "tokens":
                    tokens = analytics.token_transfer_summary(db, chain, self._optional(query, "token"))
                    tokens["registry"] = analytics.token_registry(db, chain)
                    return 200, tokens
                if topic == "token-transfers":
                    return 200, {
                        "chain": chain,
                        "transfers": analytics.token_transfers(
                            db,
                            chain,
                            token=self._optional(query, "token"),
                            address=self._optional(query, "address"),
                            token_id=self._optional(query, "token_id"),
                            limit=self._int(query, "limit", default=50, minimum=1, maximum=1000),
                        ),
                    }
                if topic == "token-balances":
                    token = self._param(query, "token")
                    return 200, analytics.token_balances(db, chain, token)
                if topic == "nft":
                    token = self._param(query, "token")
                    return 200, analytics.nft_owners(
                        db, chain, token, token_id=self._optional(query, "token_id")
                    )
                if topic == "events":
                    return 200, {
                        "chain": chain,
                        "events": analytics.contract_events(
                            db,
                            chain,
                            address=self._optional(query, "address"),
                            topic0=self._optional(query, "topic0"),
                        ),
                    }
                if topic == "top":
                    return 200, {"chain": chain, "addresses": analytics.top_addresses(db, chain)}
                if topic == "overview":
                    return 200, analytics.index_overview(db, chain)
                raise ApiError(404, f"unknown analysis topic {topic!r}", "not_found")
            finally:
                db.close()

        if head == "index" and len(parts) >= 2:
            chain = parts[1]
            adapter = self.adapter(chain)
            db = self.database()
            try:
                if method == "GET" and len(parts) >= 3 and parts[2] == "reorgs":
                    return 200, {"chain": chain, "reorgs": Indexer(db, adapter).reorgs()}
                if method == "GET":
                    return 200, analytics.index_overview(db, chain)
                if method == "POST":
                    limit = self._int(query, "limit", default=None, minimum=1)
                    report = Indexer(db, adapter).index_range(limit=limit)
                    return 200, report.as_dict()
                raise ApiError(405, "use GET or POST", "method_not_allowed")
            finally:
                db.close()

        raise ApiError(404, f"no route for /api/{'/'.join(parts)}", "not_found")

    @staticmethod
    def _param(query: Mapping[str, Sequence[str]], name: str, default: str | None = None) -> str:
        values = query.get(name)
        if values:
            return values[0]
        if default is not None:
            return default
        raise ApiError(400, f"missing required query parameter {name!r}", "invalid")

    @staticmethod
    def _optional(query: Mapping[str, Sequence[str]], name: str) -> str | None:
        values = query.get(name)
        return values[0] if values else None

    @classmethod
    def _int(
        cls,
        query: Mapping[str, Sequence[str]],
        name: str,
        *,
        default: int | None,
        minimum: int = 0,
        maximum: int | None = None,
    ) -> Any:
        raw = cls._optional(query, name)
        if raw is None or raw == "":
            return default
        if not (raw.isascii() and raw.isdigit()):
            raise ApiError(400, f"{name} must be a whole number, not {raw!r}", "invalid")
        value = int(raw)
        if value < minimum or (maximum is not None and value > maximum):
            upper = f" and at most {maximum}" if maximum is not None else ""
            raise ApiError(400, f"{name} must be at least {minimum}{upper}", "invalid")
        return value

    @classmethod
    def _height_or_latest(cls, query: Mapping[str, Sequence[str]], name: str) -> int | str:
        raw = cls._optional(query, name)
        if raw in (None, "", "latest"):
            return "latest"
        return int(cls._int(query, name, default=0))

    @staticmethod
    def _block_id(value: str) -> int | str:
        try:
            return parse_block_id(value)
        except ValidationError as exc:
            raise ApiError(400, str(exc), "invalid") from None


MAX_BODY = 64 * 1024

# The dashboard is three local files with no CDN, so it can say so: nothing
# from elsewhere loads, nothing frames it, and nothing sniffs a JSON answer
# into a script.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}


def _bound_host(server: Any) -> str:
    address = getattr(server, "server_address", ("",))
    return str(address[0] if isinstance(address, tuple) else address).lower()


def _error(kind: str, message: str) -> dict[str, Any]:
    return {"error": {"type": kind, "message": message}}


class Handler(BaseHTTPRequestHandler):
    app: ApiApp
    #: Where the static files are served from. chainlab's own dashboard by
    #: default; another application (an explorer built on chainlab, say) points
    #: it at its own build.
    web_root: Path = WEB_ROOT
    server_version = f"chainlab/{__version__}"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def do_GET(self) -> None:
        self._respond("GET")

    def do_POST(self) -> None:
        raw_length = self.headers.get("Content-Length") or "0"
        if not (raw_length.isascii() and raw_length.isdigit()) or int(raw_length) > MAX_BODY:
            self._send_json(413, _error("too_large", f"request bodies are at most {MAX_BODY} bytes"))
            return
        if int(raw_length):
            self.rfile.read(int(raw_length))
        self._respond("POST")

    def _host_allowed(self) -> bool:
        """Answer only requests addressed to this server by a loopback name.

        A web page you visit can point a domain of its own at 127.0.0.1 (DNS
        rebinding) and then read this API as if it were same-origin. The
        browser still sends that domain in the Host header, so a Host that is
        not a loopback name, or the address the server was started on, is
        refused.
        """
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return False
        if host.startswith("["):
            name = host[1 : host.find("]")] if "]" in host else host
        else:
            name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        bound = _bound_host(self.server)
        return name in {"127.0.0.1", "localhost", "::1", bound}

    def _cross_site_post(self, method: str) -> bool:
        """A POST from another site's page (the browser says so in Origin) is refused."""
        if method != "POST":
            return False
        origin = self.headers.get("Origin")
        if not origin:
            return False
        name = urllib.parse.urlsplit(origin).hostname or ""
        bound = _bound_host(self.server)
        return name.lower() not in {"127.0.0.1", "localhost", "::1", bound}

    def _respond(self, method: str) -> None:
        if not self._host_allowed():
            self._send_json(421, _error("host", "this server answers loopback names only"))
            return
        if self._cross_site_post(method):
            self._send_json(403, _error("origin", "cross-site requests are refused"))
            return
        parsed = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        try:
            status, payload = self.app.handle(method, parsed.path, query)
        except Exception as exc:  # noqa: BLE001 - a bug must still get an answer, not a dropped socket
            status, payload = 500, _error("internal", f"{type(exc).__name__}: {exc}")
        if isinstance(payload, tuple) and payload and payload[0] == "file":
            self._send_file(payload[1])
            return
        if isinstance(payload, tuple) and payload and payload[0] == "html":
            self._send_bytes(status, payload[1].encode("utf-8"), "text/html; charset=utf-8")
            return
        self._send_json(status, payload)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, indent=2, default=str).encode("utf-8")
        self._send_bytes(status, body, "application/json")

    def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for header, value in SECURITY_HEADERS.items():
            self.send_header(header, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, name: str) -> None:
        root = Path(self.web_root).resolve()
        target = (root / name).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            self._send_json(404, _error("not_found", f"no static file {name!r}"))
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send_bytes(200, target.read_bytes(), content_type)


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    verbose = False


def make_server(
    app: HttpApp,
    host: str = "127.0.0.1",
    port: int = 8080,
    *,
    web_root: str | Path | None = None,
) -> ApiServer:
    attributes: dict[str, Any] = {"app": app}
    if web_root is not None:
        attributes["web_root"] = Path(web_root)
    handler = type("BoundHandler", (Handler,), attributes)
    return ApiServer((host, port), handler)


def serve(
    app: HttpApp | None = None,
    host: str = "127.0.0.1",
    port: int = 8080,
    *,
    config_path: str | None = None,
    web_root: str | Path | None = None,
) -> None:
    app = app or ApiApp(load_config(config_path, must_exist=True))
    server = make_server(app, host, port, web_root=web_root)
    print(f"chainlab dashboard on http://{host}:{port}  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        server.server_close()
        # An application built on chainlab need not own anything to close.
        close = getattr(app, "close", None)
        if callable(close):
            close()
