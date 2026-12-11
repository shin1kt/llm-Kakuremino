import ipaddress
import socket
from typing import Any

import pytest


def _is_local(host: Any) -> bool:
    if isinstance(host, bytes):
        host = host.decode()
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _block_external_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """localhost 以外への通信はバグなので、テストを失敗させる（実装計画 §15）。

    pytest.fail の例外は BaseException 系なので、実装側の except Exception に握りつぶされない。
    """

    def guard(name: str) -> None:
        original = getattr(socket.socket, name)

        def wrapper(self: socket.socket, address: Any) -> Any:
            if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(address[0]):
                pytest.fail(f"外部への通信を検出: {address[0]}")
            return original(self, address)

        monkeypatch.setattr(socket.socket, name, wrapper)

    guard("connect")
    guard("connect_ex")

    original_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_local(host):
            pytest.fail(f"外部ホストの名前解決を検出: {host}")
        return original_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
