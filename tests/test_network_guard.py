import socket

import pytest


def test_external_connect_is_blocked() -> None:
    with socket.socket() as s, pytest.raises(pytest.fail.Exception):
        s.connect(("192.0.2.1", 80))


def test_external_name_resolution_is_blocked() -> None:
    with pytest.raises(pytest.fail.Exception):
        socket.getaddrinfo("example.com", 443)


def test_localhost_is_allowed() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        socket.create_connection(server.getsockname()).close()
