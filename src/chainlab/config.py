"""Configuration: where your nodes are, and nothing else.

The config file is JSON because the standard library parses it without help
(tomllib only arrives in 3.11). Shape:

    {
      "database": "chainlab.sqlite3",
      "chains": {
        "ethereum": {"endpoint": "http://127.0.0.1:8545", "allow_nonlocal": false},
        "bitcoin":  {"endpoint": "http://127.0.0.1:18443",
                     "cookie_file": "~/.bitcoin/regtest/.cookie"},
        "solana":   {"endpoint": "http://127.0.0.1:8899"}
      },
      "chain_specs": [
        {"key": "polygon", "kind": "evm", "name": "Polygon", "symbol": "POL",
         "network": "mainnet", "default_endpoint": "http://127.0.0.1:8547",
         "decimals": 18, "chain_id": 137, "finality_depth": 128}
      ]
    }

A `chain_specs` entry adds a chain without touching Python: the adapter is
chosen by `kind`, and everything else is data. See docs/chains.md.

A chain may list several endpoints, tried in order by
:class:`chainlab.endpoints.FallbackClient`:

    {
      "chains": {
        "ethereum": {"endpoints": ["http://127.0.0.1:8545", "http://10.0.0.5:8545"],
                     "allow_nonlocal": true}
      }
    }

Environment overrides: CHAINLAB_<CHAIN>_ENDPOINTS (comma-separated),
CHAINLAB_<CHAIN>_ENDPOINT, CHAINLAB_<CHAIN>_COOKIE_FILE,
CHAINLAB_<CHAIN>_USERNAME, CHAINLAB_<CHAIN>_PASSWORD, CHAINLAB_ALLOW_NONLOCAL,
CHAINLAB_DATABASE, CHAINLAB_CONFIG.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from chainlab.chains import CHAIN_SPECS, ChainSpec, merge_specs, resolve_spec
from chainlab.errors import ConfigError

ENV_PREFIX = "CHAINLAB_"
DEFAULT_DATABASE = "chainlab.sqlite3"
#: A chain with more endpoints than this is a configuration mistake, not a plan.
MAX_ENDPOINTS = 8


@dataclass(frozen=True)
class ChainConfig:
    key: str
    endpoint: str = ""
    username: str | None = None
    password: str | None = None
    cookie_file: str | None = None
    allow_nonlocal: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    #: Every endpoint for this chain, in the order they are tried. ``endpoint``
    #: is always the first of them, so code written for a single endpoint still
    #: works; a chain with one endpoint has a one-item tuple here.
    endpoints: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        endpoints = tuple(url for url in self.endpoints if url)
        if not endpoints:
            endpoints = (self.endpoint,) if self.endpoint else ()
        object.__setattr__(self, "endpoints", endpoints)
        object.__setattr__(self, "endpoint", endpoints[0] if endpoints else "")

    def describe(self) -> dict[str, Any]:
        """Everything except credentials, safe to print or serve."""
        return {
            "chain": self.key,
            "endpoint": self.endpoint,
            "endpoints": list(self.endpoints),
            "allow_nonlocal": self.allow_nonlocal,
            "auth": "cookie_file" if self.cookie_file else ("basic" if self.username else "none"),
        }


@dataclass(frozen=True)
class Config:
    chains: dict[str, ChainConfig]
    database: str = DEFAULT_DATABASE
    specs: dict[str, ChainSpec] = field(default_factory=lambda: dict(CHAIN_SPECS))

    def chain(self, key: str) -> ChainConfig:
        if key in self.chains:
            return self.chains[key]
        spec = resolve_spec(self.specs, key)
        return ChainConfig(key=spec.key, endpoint=spec.default_endpoint)

    def spec(self, key: str) -> ChainSpec:
        return resolve_spec(self.specs, key)


def _env(key: str) -> str | None:
    value = os.environ.get(ENV_PREFIX + key)
    return value if value else None


def _truthy(value: str | None) -> bool:
    if not value:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def default_config_path() -> Path:
    override = _env("CONFIG")
    if override:
        return Path(override).expanduser()
    return Path.cwd() / "chainlab.json"


def _flag(value: Any, name: str) -> bool:
    """A JSON boolean. The string "false" is refused rather than read as true,
    because this flag is what lets chainlab talk to another machine."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    raise ConfigError(f"{name} must be true or false (a JSON boolean), not {value!r}")


def _endpoints(
    key: str, entry: dict[str, Any], default_endpoint: str, config_path: Path
) -> tuple[str, ...]:
    """Every endpoint for one chain, in order, from the file or the environment.

    Three shapes are accepted, and the first that is present wins:

    * ``CHAINLAB_<CHAIN>_ENDPOINTS``: a comma-separated list;
    * ``CHAINLAB_<CHAIN>_ENDPOINT``: one endpoint, replacing the list;
    * ``"endpoints": [...]`` in the config, or ``"endpoint": "..."``, or the
      chain's documented local default.
    """
    env_key = key.upper()
    env_list = _env(f"{env_key}_ENDPOINTS")
    env_one = _env(f"{env_key}_ENDPOINT")
    if env_list:
        raw: Any = [part.strip() for part in env_list.split(",") if part.strip()]
        source = f"CHAINLAB_{env_key}_ENDPOINTS"
    elif env_one:
        raw = [env_one]
        source = f"CHAINLAB_{env_key}_ENDPOINT"
    elif "endpoints" in entry:
        raw = entry["endpoints"]
        source = f"{config_path}: chains.{key}.endpoints"
    else:
        raw = [entry.get("endpoint") or default_endpoint]
        source = f"{config_path}: chains.{key}.endpoint"
    if not isinstance(raw, list) or not raw:
        raise ConfigError(f"{source} must be a non-empty list of endpoint URLs")
    urls: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"{source}: every endpoint must be a non-empty string, got {item!r}")
        urls.append(item.strip())
    if len(urls) > MAX_ENDPOINTS:
        raise ConfigError(
            f"{source}: at most {MAX_ENDPOINTS} endpoints per chain, got {len(urls)}"
        )
    if len(set(urls)) != len(urls):
        raise ConfigError(f"{source}: the same endpoint is listed twice")
    return tuple(urls)


def load_config(path: str | Path | None = None, *, must_exist: bool = False) -> Config:
    """Load config from a file if it exists, then apply environment overrides.

    A missing file is not an error: every chain falls back to its documented
    local development endpoint. With ``must_exist`` (what the CLI passes for
    ``--config``), a named file that is not there is an error.
    """
    config_path = Path(path).expanduser() if path else default_config_path()
    if must_exist and path and not config_path.exists():
        # The command line asks for this: a file someone named on it must be
        # there, or a typo would quietly fall back to the default endpoints.
        raise ConfigError(f"config file {config_path} does not exist")
    raw: dict[str, Any] = {}
    if config_path.exists():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{config_path}: not valid JSON: {exc}") from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(f"{config_path}: cannot read it: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{config_path}: top level must be a JSON object")

    chain_entries = raw.get("chains", {})
    if not isinstance(chain_entries, dict):
        raise ConfigError(f"{config_path}: 'chains' must be an object")

    global_nonlocal = _truthy(_env("ALLOW_NONLOCAL")) or _flag(raw.get("allow_nonlocal"), "allow_nonlocal")
    database = _env("DATABASE") or str(raw.get("database") or DEFAULT_DATABASE)

    declared = raw.get("chain_specs", [])
    if not isinstance(declared, list):
        raise ConfigError(f"{config_path}: 'chain_specs' must be a list of objects")
    specs = merge_specs(CHAIN_SPECS, declared)

    chains: dict[str, ChainConfig] = {}
    for key, spec in specs.items():
        entry = chain_entries.get(key, {})
        if not isinstance(entry, dict):
            raise ConfigError(f"{config_path}: chains.{key} must be an object")
        env_key = key.upper()
        endpoints = _endpoints(key, entry, spec.default_endpoint, config_path)
        chains[key] = ChainConfig(
            key=key,
            endpoint=endpoints[0],
            endpoints=endpoints,
            username=_env(f"{env_key}_USERNAME") or entry.get("username"),
            password=_env(f"{env_key}_PASSWORD") or entry.get("password"),
            cookie_file=_env(f"{env_key}_COOKIE_FILE") or entry.get("cookie_file"),
            allow_nonlocal=_flag(entry.get("allow_nonlocal"), f"chains.{key}.allow_nonlocal")
            or global_nonlocal,
        )
    return Config(chains=chains, database=database, specs=specs)


def write_example_config(path: str | Path, specs: dict[str, ChainSpec] | None = None) -> Path:
    """Write a config file that names only local development endpoints."""
    specs = specs or CHAIN_SPECS
    payload = {
        "_comment": (
            "chainlab config. Endpoints must be nodes you run yourself. "
            "Hosted RPC providers and explorers are refused by the client."
        ),
        "database": DEFAULT_DATABASE,
        "chains": {
            spec.key: {"endpoint": spec.default_endpoint, "allow_nonlocal": False} for spec in specs.values()
        },
    }
    target = Path(path).expanduser()
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return target
