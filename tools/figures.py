"""Draw the README's figures from the code.

Nothing in these pictures is typed by hand:

* ``banner.svg``       the chains come from ``CHAIN_SPECS``, the refused hosts
                       from the denylist in ``rpc.py``, the outputs from the
                       index schema;
* ``policy.svg``       every verdict is ``check_endpoint`` run on that URL;
* ``capabilities.svg`` each cell is what that adapter's ``capabilities()`` says;
* ``pipeline.svg``     the index tables are parsed out of ``schema.sql``;
* ``bench.svg``        reads ``docs/assets/bench.json`` (``tools/bench.py``).

    python tools/figures.py           # rewrite docs/assets/*.svg
    python tools/figures.py --check   # exit 1 if a committed figure is stale

``tests/test_figures.py`` runs the check, so a change to the code that would
change a picture fails CI until the picture is regenerated.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chainlab import __version__  # noqa: E402
from chainlab.adapters import create_adapter  # noqa: E402
from chainlab.chains import CHAIN_SPECS  # noqa: E402
from chainlab.config import ChainConfig  # noqa: E402
from chainlab.errors import PolicyError  # noqa: E402
from chainlab.rpc import BLOCKED_HOST_PATTERNS, LOCAL_HOSTS, check_endpoint, parse_endpoint  # noqa: E402

ASSETS = ROOT / "docs" / "assets"
SCHEMA = ROOT / "src" / "chainlab" / "indexer" / "schema.sql"

BG_0, BG_1 = "#070b16", "#0f1830"
GRID = "#16223d"
INK = "#eef2ff"
INK_2 = "#97a3c2"
INK_3 = "#5d6a8c"
CYAN = "#22d3ee"
VIOLET = "#a78bfa"
GREEN = "#34d399"
RED = "#fb7185"
AMBER = "#fbbf24"
BLUE = "#60a5fa"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"
SANS = "-apple-system, 'Segoe UI', Inter, Helvetica, Arial, sans-serif"

KIND_COLOR = {"bitcoin": AMBER, "evm": VIOLET, "solana": GREEN, "cosmos": BLUE}
KIND_LABEL = {"bitcoin": "Bitcoin family", "evm": "EVM", "solana": "Solana", "cosmos": "Cosmos"}


def _text(x: float, y: float, body: str, *, size: float = 14, fill: str = INK, **attrs: str) -> str:
    extra = "".join(f' {key.replace("_", "-")}="{value}"' for key, value in attrs.items())
    return f'<text x="{x:g}" y="{y:g}" font-size="{size:g}" fill="{fill}"{extra}>{escape(body)}</text>'


def _open(width: int, height: int, label: str) -> list[str]:
    return [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}">'
        ),
        f"<title>{escape(label)}</title>",
        "<defs>",
        (
            '<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{BG_0}"/><stop offset="1" stop-color="{BG_1}"/>'
            "</linearGradient>"
        ),
        (
            '<pattern id="grid" width="28" height="28" patternUnits="userSpaceOnUse">'
            f'<path d="M28 0H0V28" fill="none" stroke="{GRID}" stroke-width="1"/></pattern>'
        ),
        (
            '<linearGradient id="beam" x1="0" x2="1">'
            f'<stop offset="0" stop-color="{CYAN}"/><stop offset="1" stop-color="{VIOLET}"/>'
            "</linearGradient>"
        ),
        (
            '<filter id="glow" x="-50%" y="-50%" width="200%" height="200%">'
            '<feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/>'
            '<feMergeNode in="SourceGraphic"/></feMerge></filter>'
        ),
        "</defs>",
        f'<rect width="{width}" height="{height}" rx="18" fill="url(#bg)"/>',
        f'<rect width="{width}" height="{height}" rx="18" fill="url(#grid)" opacity=".6"/>',
    ]


def _port(url: str) -> str:
    endpoint = parse_endpoint(url)
    return f":{endpoint.port}" if endpoint.port else ""


def _schema_tables() -> list[str]:
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SCHEMA.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------- banner


def banner() -> str:
    width, height = 1200, 340
    specs = list(CHAIN_SPECS.values())
    refused = list(BLOCKED_HOST_PATTERNS)
    label = "chainlab: your nodes in, one policy gate, an index and an API out"
    out = _open(width, height, label)
    out += [
        "<style>",
        "@keyframes dash{to{stroke-dashoffset:-56}}",
        "@keyframes pulse{0%,100%{opacity:.35}50%{opacity:1}}",
        "@keyframes ring{0%{r:6;opacity:.9}100%{r:16;opacity:0}}",
        f"@keyframes cycle{{0%{{opacity:0}}2%{{opacity:1}}{100 / 12 - 2:.2f}%{{opacity:1}}"
        f"{100 / 12:.2f}%{{opacity:0}}100%{{opacity:0}}}}",
        "@keyframes scan{0%{transform:translateY(0)}100%{transform:translateY(150px)}}",
        ".wire{stroke-dasharray:8 20;animation:dash 1.8s linear infinite}",
        ".pulse{animation:pulse 2.6s ease-in-out infinite}",
        ".ring{animation:ring 2.2s ease-out infinite}",
        ".deny{opacity:0;animation:cycle 24s linear infinite}",
        ".deny.first{opacity:1}",
        ".scan{animation:scan 3.2s ease-in-out infinite alternate}",
        "@media (prefers-reduced-motion: reduce){.wire,.pulse,.ring,.deny,.scan{animation:none}}",
        "</style>",
        f'<g font-family="{SANS}">',
        _text(48, 78, "chainlab", size=52, font_weight="800", letter_spacing="-1"),
        _text(
            50,
            110,
            "Every number from a node you run. No explorers. No hosted RPC. No paid services.",
            size=17,
            fill=INK_2,
        ),
        _text(width - 48, 78, f"v{__version__}", size=15, fill=INK_3, text_anchor="end", font_family=MONO),
        "</g>",
    ]

    # Left: the nodes, one chip per built-in chain.
    top, row = 140, 27
    for index, spec in enumerate(specs):
        y = top + index * row
        color = KIND_COLOR.get(spec.kind, INK_2)
        delay = f"{index * 0.3:.1f}s"
        out += [
            f'<rect x="48" y="{y}" width="250" height="22" rx="11" fill="#0b1328" stroke="{color}" '
            'stroke-opacity=".55"/>',
            f'<circle cx="62" cy="{y + 11}" r="4" fill="{color}" class="pulse" style="animation-delay:{delay}"/>',
            _text(74, y + 15.5, spec.name, size=12.5, fill=INK, font_family=SANS),
            _text(290, y + 15.5, f"{spec.symbol} {_port(spec.default_endpoint)}", size=11, fill=INK_2,
                  text_anchor="end", font_family=MONO),
            f'<path d="M298 {y + 11} C 360 {y + 11}, 380 236, 448 236" fill="none" stroke="{color}" '
            f'stroke-opacity=".7" stroke-width="1.5" class="wire" style="animation-delay:{delay}"/>',
        ]
    out.append(_text(48, top - 8, "YOUR NODES", size=10.5, fill=INK_3, font_family=MONO, letter_spacing="2"))

    # Centre: the policy gate.
    gx, gy, gw, gh = 448, 150, 300, 172
    out += [
        f'<rect x="{gx}" y="{gy}" width="{gw}" height="{gh}" rx="16" fill="#0a1124" stroke="url(#beam)" '
        'stroke-width="1.6" filter="url(#glow)"/>',
        f'<g clip-path="inset(0)"><rect x="{gx + 8}" y="{gy + 8}" width="{gw - 16}" height="2" fill="{CYAN}" '
        'opacity=".35" class="scan"/></g>',
        _text(gx + 20, gy + 30, "ENDPOINT POLICY", size=10.5, fill=CYAN, font_family=MONO, letter_spacing="2"),
        _text(gx + 20, gy + 58, "allowed", size=13, fill=GREEN, font_family=SANS, font_weight="600"),
        _text(gx + 92, gy + 58, " · ".join(sorted(LOCAL_HOSTS - {"0.0.0.0"})), size=12.5, fill=INK, font_family=MONO),
        _text(gx + 20, gy + 80, "your LAN node, only with allow_nonlocal", size=12, fill=INK_2, font_family=SANS),
        _text(gx + 20, gy + 110, "refused", size=13, fill=RED, font_family=SANS, font_weight="600"),
        _text(gx + 92, gy + 110, f"{len(refused)} hosted APIs and explorers, by name", size=12, fill=INK_2,
              font_family=SANS),
    ]
    shown = refused[:: max(1, len(refused) // 12)][:12]
    for index, host in enumerate(shown):
        classes = "deny first" if index == 0 else "deny"
        out.append(
            f'<g class="{classes}" style="animation-delay:{index * 2}s">'
            + _text(gx + 20, gy + 142, f"× {host}", size=15, fill=RED, font_family=MONO)
            + _text(gx + gw - 20, gy + 142, "before a socket opens", size=11, fill=INK_3, text_anchor="end",
                    font_family=SANS)
            + "</g>"
        )

    # Right: what comes out.
    tables = _schema_tables()
    outputs = [
        ("SQLite index", f"{len(tables)} tables, exact integers", CYAN),
        ("REST API + dashboard", "127.0.0.1:8080, no CDN", VIOLET),
        ("CLI", "every command takes --json", GREEN),
        ("local signing", "secp256k1 · ed25519, pure Python", AMBER),
    ]
    for index, (name, detail, color) in enumerate(outputs):
        y = 152 + index * 44
        out += [
            f'<path d="M{gx + gw} 236 C {gx + gw + 50} 236, 830 {y + 17}, 880 {y + 17}" fill="none" '
            f'stroke="{color}" stroke-opacity=".75" stroke-width="1.5" class="wire" '
            f'style="animation-delay:{index * 0.4:.1f}s"/>',
            f'<rect x="880" y="{y}" width="272" height="34" rx="10" fill="#0b1328" stroke="{color}" '
            'stroke-opacity=".5"/>',
            f'<circle cx="896" cy="{y + 17}" r="6" fill="none" stroke="{color}" class="ring"/>',
            f'<circle cx="896" cy="{y + 17}" r="3.5" fill="{color}"/>',
            _text(910, y + 15, name, size=13, fill=INK, font_family=SANS, font_weight="600"),
            _text(910, y + 28, detail, size=10.5, fill=INK_2, font_family=MONO),
        ]
    out.append(_text(880, 142, "ON YOUR DISK", size=10.5, fill=INK_3, font_family=MONO, letter_spacing="2"))
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------- policy

POLICY_SAMPLES = [
    ("http://127.0.0.1:8545", "anvil on this machine"),
    ("http://localhost:18443", "bitcoind regtest"),
    ("http://[::1]:8899", "solana-test-validator, IPv6"),
    ("http://192.168.1.20:8545", "your node on another box"),
    ("https://mainnet.infura.io/v3/KEY", "hosted RPC"),
    ("https://eth-mainnet.g.alchemy.com/v2/KEY", "hosted RPC, subdomain"),
    ("https://mainnet.infura.io./v3/KEY", "hosted RPC, trailing dot"),
    ("https://api.etherscan.io/api", "explorer API"),
    ("https://mempool.space/api", "explorer API"),
    ("ftp://127.0.0.1/", "not HTTP"),
]


def _verdict(url: str, allow_nonlocal: bool) -> tuple[bool, str]:
    try:
        check_endpoint(url, allow_nonlocal=allow_nonlocal)
    except PolicyError as exc:
        message = str(exc)
        if "hosted blockchain API" in message:
            return False, "denylisted"
        if "not on this machine" in message:
            return False, "not local"
        if "only http and https" in message:
            return False, "scheme"
        return False, "refused"
    return True, "allowed"


def policy() -> str:
    width = 1200
    row = 36
    top = 118
    height = top + row * len(POLICY_SAMPLES) + 40
    out = _open(width, height, "The endpoint policy, run on ten URLs with allow_nonlocal off and on")
    out += [
        f'<g font-family="{SANS}">',
        _text(40, 50, "The endpoint policy, run", size=24, font_weight="700"),
        _text(
            40,
            76,
            "Each cell is check_endpoint(url, allow_nonlocal=…) evaluated when this figure was drawn.",
            size=14,
            fill=INK_2,
        ),
        _text(40, top - 14, "ENDPOINT", size=10.5, fill=INK_3, font_family=MONO, letter_spacing="2"),
        _text(760, top - 14, "DEFAULT", size=10.5, fill=INK_3, font_family=MONO, letter_spacing="2"),
        _text(960, top - 14, "ALLOW_NONLOCAL", size=10.5, fill=INK_3, font_family=MONO, letter_spacing="2"),
    ]
    for index, (url, note) in enumerate(POLICY_SAMPLES):
        y = top + index * row
        if index % 2 == 0:
            out.append(f'<rect x="24" y="{y - 2}" width="{width - 48}" height="{row - 4}" rx="8" fill="#0b1328"/>')
        out.append(_text(40, y + 20, url, size=13.5, fill=INK, font_family=MONO))
        out.append(_text(560, y + 20, note, size=12, fill=INK_2))
        for column, allow in ((760, False), (960, True)):
            ok, reason = _verdict(url, allow)
            color = GREEN if ok else RED
            out += [
                f'<rect x="{column}" y="{y + 4}" width="170" height="22" rx="11" fill="{color}" '
                'fill-opacity=".12" stroke="' + color + '" stroke-opacity=".6"/>',
                _text(column + 14, y + 19.5, ("✓ " if ok else "× ") + reason, size=12.5, fill=color,
                      font_family=MONO),
            ]
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- capabilities

CAPABILITY_ORDER = ["blocks", "transactions", "balance", "history", "contracts", "programs", "broadcast", "signing"]


def _fit(text: str, limit: int = 22) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _classify(text: str) -> tuple[str, str]:
    """Sort a capability sentence into node / index / local / limited / none."""
    lower = text.lower()
    inside = re.search(r"\(([^)]*)\)", text)
    if lower.startswith("not implemented"):
        return "none", "not implemented"
    if lower.startswith("indexer only"):
        return "index", "local index"
    if lower.startswith("local"):
        detail = text.split(",", 1)[1] if "," in text else "local"
        return "local", _fit(detail.split(" + ")[0])
    if " only" in lower.split(":")[0]:
        return "limited", _fit(text.split(":")[0])
    first = text.split()[0]
    if re.match(r"^[a-z]+[A-Z]\w*$", first):  # a JSON-RPC method named first
        return "node", _fit(first)
    if lower.startswith("node") or inside:
        detail = inside.group(1) if inside else "node"
        if detail.startswith("/"):
            detail = "REST " + detail.rstrip("/").rsplit("/", 1)[-1]
        return "node", _fit(re.split(r" / |;| over |,", detail)[0])
    return "limited", _fit(text.split(";")[0])


def capabilities() -> str:
    seen: dict[str, dict[str, str]] = {}
    examples: dict[str, list[str]] = {}
    for key, spec in CHAIN_SPECS.items():
        examples.setdefault(spec.kind, []).append(spec.name)
        if spec.kind in seen:
            continue
        adapter = create_adapter(key, ChainConfig(key=key, endpoint=spec.default_endpoint))
        seen[spec.kind] = adapter.capabilities()
    kinds = [kind for kind in ("bitcoin", "evm", "solana", "cosmos") if kind in seen]
    columns = [name for name in CAPABILITY_ORDER if any(name in caps for caps in seen.values())]
    left, top, cell_w, cell_h = 220, 120, 134, 62
    width = left + cell_w * len(columns) + 40
    height = top + cell_h * len(kinds) + 70
    colors = {"node": CYAN, "index": VIOLET, "local": GREEN, "limited": AMBER, "none": INK_3}
    out = _open(width, height, "What each adapter does, from its own capabilities()")
    out += [
        f'<g font-family="{SANS}">',
        _text(40, 50, "What each adapter does", size=24, font_weight="700"),
        _text(40, 76, "Read from each adapter's capabilities() when this figure was drawn.", size=14, fill=INK_2),
    ]
    for column, name in enumerate(columns):
        out.append(_text(left + column * cell_w + cell_w / 2, top - 12, name.upper(), size=10.5, fill=INK_3,
                         font_family=MONO, letter_spacing="1.5", text_anchor="middle"))
    for row_index, kind in enumerate(kinds):
        y = top + row_index * cell_h
        out.append(_text(40, y + 28, KIND_LABEL[kind], size=15, fill=KIND_COLOR[kind], font_weight="700"))
        out.append(_text(40, y + 46, _fit(", ".join(examples[kind]), 30), size=11, fill=INK_2))
        caps = seen[kind]
        for column, name in enumerate(columns):
            x = left + column * cell_w
            if name not in caps:
                out.append(f'<rect x="{x + 4}" y="{y + 6}" width="{cell_w - 8}" height="{cell_h - 12}" rx="8" '
                           f'fill="none" stroke="{GRID}" stroke-dasharray="3 4"/>')
                continue
            status, detail = _classify(caps[name])
            color = colors[status]
            out += [
                f'<rect x="{x + 4}" y="{y + 6}" width="{cell_w - 8}" height="{cell_h - 12}" rx="8" '
                f'fill="{color}" fill-opacity=".10" stroke="{color}" stroke-opacity=".55"/>',
                _text(x + cell_w / 2, y + 28, status, size=12, fill=color, font_family=MONO,
                      text_anchor="middle", font_weight="700"),
                _text(x + cell_w / 2, y + 44, detail, size=9.5, fill=INK_2, font_family=MONO,
                      text_anchor="middle"),
            ]
    legend_y = top + cell_h * len(kinds) + 32
    for index, (status, meaning) in enumerate(
        [("node", "asked of your node"), ("index", "from the local index"), ("local", "done in chainlab"),
         ("limited", "partial, by design"), ("none", "not implemented")]
    ):
        x = 40 + index * 200
        out += [
            f'<rect x="{x}" y="{legend_y - 11}" width="14" height="14" rx="4" fill="{colors[status]}" '
            'fill-opacity=".25" stroke="' + colors[status] + '"/>',
            _text(x + 22, legend_y, f"{status}: {meaning}", size=12, fill=INK_2),
        ]
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


# -------------------------------------------------------------------- pipeline


def pipeline() -> str:
    tables = _schema_tables()
    kinds = sorted({spec.kind for spec in CHAIN_SPECS.values()}, key=list(KIND_COLOR).index)
    width, height = 1200, 470
    out = _open(width, height, "How a request travels through chainlab")
    out += [
        "<style>.wire{stroke-dasharray:6 14;animation:dash 1.6s linear infinite}"
        "@keyframes dash{to{stroke-dashoffset:-40}}"
        "@media (prefers-reduced-motion: reduce){.wire{animation:none}}</style>",
        f'<g font-family="{SANS}">',
        _text(40, 50, "How a request travels", size=24, font_weight="700"),
        _text(40, 76, "Adapters from CHAIN_SPECS, tables parsed from schema.sql.", size=14, fill=INK_2),
    ]

    def box(x: float, y: float, w: float, h: float, title: str, lines: list[str], color: str) -> None:
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#0b1328" stroke="{color}" '
                   'stroke-opacity=".65"/>')
        out.append(_text(x + 16, y + 26, title, size=14, fill=color, font_weight="700"))
        for index, line in enumerate(lines):
            out.append(_text(x + 16, y + 48 + index * 18, line, size=11.5, fill=INK_2, font_family=MONO))

    def wire(x1: float, y1: float, x2: float, y2: float, color: str) -> None:
        mid = (x1 + x2) / 2
        out.append(f'<path d="M{x1} {y1} C {mid} {y1}, {mid} {y2}, {x2} {y2}" fill="none" stroke="{color}" '
                   'stroke-width="1.6" stroke-opacity=".8" class="wire"/>')

    box(40, 110, 200, 120, "you", ["chainlab <command>", "chainlab serve", "dashboard :8080"], INK)
    box(290, 110, 210, 120, "config", ["chainlab.json", "chain_specs: any EVM", "CHAINLAB_* env"], INK_2)
    box(550, 110, 230, 120, "endpoint policy", ["loopback only", f"{len(BLOCKED_HOST_PATTERNS)} hosts refused",
                                                "no redirects, no proxy"], CYAN)
    wire(240, 170, 290, 170, INK_2)
    wire(500, 170, 550, 170, CYAN)
    for index, kind in enumerate(kinds):
        y = 100 + index * 62
        color = KIND_COLOR[kind]
        box(830, y, 150, 50, f"{kind} adapter", [], color)
        names = [spec.name for spec in CHAIN_SPECS.values() if spec.kind == kind]
        listed = ", ".join(names)
        if len(listed) > 21:
            listed = f"{names[0]} +{len(names) - 1} more"
        out.append(_text(845, y + 42, listed, size=10.5, fill=INK_2, font_family=MONO))
        wire(780, 170, 830, y + 25, color)
        out.append(f'<rect x="1020" y="{y + 8}" width="140" height="34" rx="17" fill="{color}" fill-opacity=".12" '
                   f'stroke="{color}" stroke-opacity=".6"/>')
        out.append(_text(1090, y + 30, "your node", size=12, fill=color, text_anchor="middle", font_family=MONO))
        wire(980, y + 25, 1020, y + 25, color)

    # The index, with its tables.
    box(290, 280, 490, 160, "indexer → SQLite (chainlab.sqlite3)", [], VIOLET)
    for index, table in enumerate(tables):
        column, line = divmod(index, 4)
        out.append(_text(306 + column * 160, 330 + line * 22, table, size=12, fill=INK, font_family=MONO))
    out.append(_text(306, 428, "reorgs detected and repaired · finality tracked · amounts as exact strings",
                     size=11, fill=INK_2))
    wire(830, 125, 780, 330, VIOLET)
    box(40, 280, 200, 160, "analysis", ["address activity", "balance history", "daily counts",
                                         "token transfers", "NFT owners", "contract events"], GREEN)
    wire(290, 360, 240, 360, GREEN)
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------- bench


def bench() -> str:
    data = json.loads((ASSETS / "bench.json").read_text(encoding="utf-8"))
    rows = data["results"]
    left, top, bar_h, gap = 330, 110, 24, 12
    chart_w = 700
    width = left + chart_w + 150
    height = top + len(rows) * (bar_h + gap) + 60
    low = 10 ** math.floor(math.log10(min(row["median_us"] for row in rows)))
    high = 10 ** math.ceil(math.log10(max(row["median_us"] for row in rows)))
    span = math.log10(high) - math.log10(low)

    def x_of(value: float) -> float:
        return left + chart_w * (math.log10(value) - math.log10(low)) / span

    group_color = {"hash": CYAN, "encode": GREEN, "sign": VIOLET, "transaction": AMBER}
    out = _open(width, height, "How fast chainlab's pure-Python primitives are")
    out += [
        f'<g font-family="{SANS}">',
        _text(40, 50, "Pure Python, measured", size=24, font_weight="700"),
        _text(
            40,
            76,
            f"Median per call, log scale · {data['implementation']} {data['python']} · {data['processor']}"[:110],
            size=13,
            fill=INK_2,
        ),
    ]
    power = low
    while power <= high:
        x = x_of(power)
        label = f"{power:g} µs" if power < 1000 else f"{power / 1000:g} ms"
        out.append(f'<line x1="{x:.1f}" y1="{top - 8}" x2="{x:.1f}" y2="{height - 40}" stroke="{GRID}"/>')
        out.append(_text(x, height - 22, label, size=11, fill=INK_3, text_anchor="middle", font_family=MONO))
        power *= 10
    for index, row in enumerate(rows):
        y = top + index * (bar_h + gap)
        color = group_color.get(row["group"], INK_2)
        value = row["median_us"]
        end = x_of(value)
        label = f"{value:,.1f} µs" if value < 1000 else f"{value / 1000:,.2f} ms"
        out += [
            _text(left - 14, y + 17, row["operation"], size=13, fill=INK, text_anchor="end"),
            f'<rect x="{left}" y="{y}" width="{max(end - left, 2):.1f}" height="{bar_h}" rx="6" fill="{color}" '
            'fill-opacity=".85"/>',
            _text(end + 8, y + 17, label, size=12, fill=INK_2, font_family=MONO),
        ]
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


FIGURES = {
    "banner.svg": banner,
    "policy.svg": policy,
    "capabilities.svg": capabilities,
    "pipeline.svg": pipeline,
    "bench.svg": bench,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if a committed figure is stale")
    args = parser.parse_args(argv)
    ASSETS.mkdir(parents=True, exist_ok=True)
    stale = []
    for name, draw in FIGURES.items():
        path = ASSETS / name
        svg = draw()
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != svg:
                stale.append(name)
        else:
            path.write_text(svg, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
    if stale:
        print("stale figures (run python tools/figures.py): " + ", ".join(stale), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
