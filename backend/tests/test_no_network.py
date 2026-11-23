"""The test suite cannot reach the network (``_no_network`` in tests/conftest.py).

A forgotten mock must fail its test instead of calling a real API: the suite
runs in CI without a key, and a test must never use one.

These tests try on purpose, so each clears the record of attempts that the
guard checks when the test ends.
"""

from __future__ import annotations

import contextlib
import socket

import httpx
import pytest


def test_a_connection_to_another_machine_is_refused(_no_network: list[str]) -> None:
    with socket.socket() as sock, pytest.raises(OSError, match="tests may not use the network"):
        sock.connect(("203.0.113.7", 443))
    assert _no_network == ["connect to 203.0.113.7"]
    _no_network.clear()


def test_create_connection_is_refused_before_it_resolves(_no_network: list[str]) -> None:
    with pytest.raises(OSError, match="tests may not use the network"):
        socket.create_connection(("203.0.113.7", 443), timeout=1)
    assert _no_network == ["look up 203.0.113.7"]
    _no_network.clear()


def test_a_name_lookup_is_refused(_no_network: list[str]) -> None:
    with pytest.raises(OSError, match="look up api.openai.com"):
        socket.getaddrinfo("api.openai.com", 443)
    assert _no_network == ["look up api.openai.com"]
    _no_network.clear()


def test_an_http_client_is_refused(_no_network: list[str]) -> None:
    with pytest.raises(httpx.ConnectError):
        httpx.get("https://openrouter.ai/api/v1/models", timeout=1)
    assert _no_network == ["look up openrouter.ai"]
    _no_network.clear()


def test_a_refusal_that_code_swallows_still_fails_the_test(_no_network: list[str]) -> None:
    """Code under test may catch the error; the record is what counts."""
    with contextlib.suppress(OSError):  # what a careless client would do
        socket.getaddrinfo("prometheus.example", 9090)
    assert _no_network == ["look up prometheus.example"]
    _no_network.clear()


def test_loopback_still_works(_no_network: list[str]) -> None:
    """asyncio on Windows connects a local socket pair to itself."""
    left, right = socket.socketpair()
    try:
        left.sendall(b"ok")
        assert right.recv(2) == b"ok"
    finally:
        left.close()
        right.close()
    assert _no_network == []
