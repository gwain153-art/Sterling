"""Starts Sterling on one socket that takes both IPv6 and IPv4.

Phones find the box as sterling.local, which can resolve to IPv6 only, while the wall, the voice service and
anything using the plain IP come over IPv4. Uvicorn's --host "::" is IPv6-only (asyncio sets IPV6_V6ONLY),
so the socket is made here with dual stack on and handed to uvicorn."""
from __future__ import annotations

import os
import socket

import uvicorn


def dual_stack_socket(port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    s.bind(("::", port))
    return s


def main() -> None:
    port = int(os.getenv("PORT", "8000"))
    config = uvicorn.Config("sterling.main:get_app", factory=True, port=port, log_level="info")
    uvicorn.Server(config).run(sockets=[dual_stack_socket(port)])


if __name__ == "__main__":
    main()
