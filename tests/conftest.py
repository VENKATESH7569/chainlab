"""Test setup: no network, ever.

The suite must pass on a machine with no internet and no blockchain node, so
every test runs with sockets disabled. The adapter tests replay responses that
were recorded from a real devnet and a real regtest node; nothing here dials
out.
"""

from __future__ import annotations

import json
import pathlib
import socket
from typing import Any

import pytest

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "loopback: the test may connect to 127.0.0.1 / ::1 (a server it started itself); "
        "every other address is still refused",
    )


@pytest.fixture(autouse=True)
def no_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("a test tried to open a network socket")

    if request.node.get_closest_marker("loopback") is None:
        monkeypatch.setattr(socket.socket, "connect", refuse)
        monkeypatch.setattr(socket.socket, "connect_ex", refuse)
        monkeypatch.setattr(socket, "create_connection", refuse)
        return

    # Loopback tests talk to a server they started on this machine. Anything
    # else still fails loudly, so "the e2e tests passed" never means "the
    # internet was there".
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _host(address: Any) -> str:
        return str(address[0] if isinstance(address, tuple) else address)

    def connect(self: socket.socket, address: Any) -> None:
        if _host(address) not in LOCAL_ADDRESSES:
            refuse()
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if _host(address) not in LOCAL_ADDRESSES:
            refuse()
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)


LOCAL_ADDRESSES = {"127.0.0.1", "::1"}


@pytest.fixture
def fixtures_dir() -> pathlib.Path:
    return FIXTURES


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
