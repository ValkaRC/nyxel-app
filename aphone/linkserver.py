"""The listening side of the phone link.

Bound to one LAN address, one request per connection, one line of JSON in and
one line out. Every request goes through LinkGuard before the handler sees it,
so an unpaired or malformed message never reaches anything that can act.
"""
from __future__ import annotations

import socket
import threading

from .link import LinkGuard, decode, encode, is_lan, pick_bind_address


class LinkServer:
    def __init__(self, guard: LinkGuard, handler=None, host: str | None = None,
                 port: int = 47_321, max_bytes: int = 64_000):
        self.guard = guard
        self.handler = handler or (lambda req: {"ok": True, "echo": req.get("action")})
        self.host = host
        self.port = port
        self.max_bytes = max_bytes
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ------------------------------------------------------------------ address
    def resolve_host(self) -> str:
        if self.host:
            if not is_lan(self.host):
                raise ValueError(f"refusing to listen on a non-LAN address: {self.host}")
            return self.host
        host = pick_bind_address(_local_addresses())
        if host is None:
            raise ValueError("no LAN address found; the phone cannot reach this machine")
        return host

    # -------------------------------------------------------------------- serve
    def start(self, background: bool = True) -> tuple[str, int]:
        """Bind and, unless told otherwise, serve on a background thread.

        `background=False` binds only; the caller then drives `poll()`. That is
        how the tests run, and it is also the honest shape for a machine where a
        new thread is not free: the accept loop is a plain call.
        """
        host = self.resolve_host()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, self.port))
        sock.listen(8)
        sock.settimeout(0.4)
        self._sock = sock
        self.host, self.port = sock.getsockname()
        if background:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self.host, self.port

    def poll(self, timeout: float | None = None) -> bool:
        """Accept and answer one connection. True if one was handled."""
        if self._sock is None:
            raise RuntimeError("the server is not started")
        old = self._sock.gettimeout()
        try:
            self._sock.settimeout(timeout if timeout is not None else old)
            try:
                conn, peer = self._sock.accept()
            except (socket.timeout, OSError):
                return False
            with conn:
                self._serve_one(conn, peer[0])
            return True
        finally:
            if self._sock is not None and self._sock.fileno() != -1:
                try:
                    self._sock.settimeout(old)
                except OSError:
                    pass

    def _loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, peer = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    self._serve_one(conn, peer[0])
                except OSError:
                    continue

    def _serve_one(self, conn: socket.socket, peer: str) -> None:
        conn.settimeout(5.0)
        data = b""
        while b"\n" not in data and len(data) <= self.max_bytes:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        req = decode(data.split(b"\n", 1)[0], limit=self.max_bytes)
        conn.sendall(encode(self.handle(req, peer)))

    def handle(self, req: dict | None, peer: str) -> dict:
        """One request in, one answer out. Pure enough to test without a socket."""
        if req is None:
            return {"ok": False, "reason": "malformed request"}
        if not is_lan(peer):
            return {"ok": False, "reason": "not on the local network"}
        if req.get("action") == "pair":
            pairing = getattr(self, "pairing", None)
            if pairing is None:
                return {"ok": False, "reason": "no pairing is open"}
            return self.guard.pair(pairing, str(req.get("code", "")),
                                   str(req.get("device_id", "")), str(req.get("name", "")))
        ok, why = self.guard.authorize(req, peer=peer)
        if not ok:
            return {"ok": False, "reason": why}
        out = self.handler(req)
        out.setdefault("ok", True)
        return out

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)


def _local_addresses() -> list[str]:
    addrs = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.append(info[4][0])
    except OSError:
        pass
    addrs.append("127.0.0.1")
    return addrs
