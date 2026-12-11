"""The model as a server on localhost, instead of a process per decision.

Every decision used to be a fresh `llama-cli` run: load the model, read the
prompt, answer, exit. On a small machine that is seconds of work thrown away
between two answers, and the voice path pays it every time the user speaks.

So: start `llama-server` once on 127.0.0.1, keep it warm, and ask it. Nothing
leaves the machine — this is a localhost socket, not the internet — and the
server is stopped when the program stops.

The grammar still applies: llama-server takes a GBNF grammar with the request, so
the model cannot answer outside the shape we accept, exactly as before.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServerError(RuntimeError):
    pass


class LlamaServer:
    """One warm model, answering over localhost."""

    def __init__(self, bin_path: str, model_path: str, threads: int = 4, ctx: int = 2048,
                 port: int | None = None, log_path: str = "", startup_timeout: float = 90.0):
        self.bin = bin_path
        self.model = model_path
        self.threads = threads
        self.ctx = ctx
        self.port = port or free_port()
        self.log_path = log_path or os.path.join(os.path.dirname(os.path.abspath(model_path)),
                                                 "server.log")
        self.startup_timeout = startup_timeout
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self.requests = 0
        self.total_s = 0.0

    # ------------------------------------------------------------------ life
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> str:
        if self.running:
            return self.url
        for path in (self.bin, self.model):
            if not os.path.exists(path):
                raise ServerError(f"missing: {path}")
        os.makedirs(os.path.dirname(os.path.abspath(self.log_path)), exist_ok=True)
        log = open(self.log_path, "wb")
        cmd = [self.bin, "-m", self.model, "-c", str(self.ctx), "-t", str(self.threads),
               "--host", "127.0.0.1", "--port", str(self.port)]
        self.proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
        self.started_at = time.time()
        deadline = time.time() + self.startup_timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise ServerError("the model server exited while starting; see " + self.log_path)
            try:
                with urllib.request.urlopen(f"{self.url}/health", timeout=1.0) as r:
                    if r.status == 200:
                        return self.url
            except (urllib.error.URLError, OSError):
                time.sleep(0.2)
        self.stop()
        raise ServerError("the model server did not come up in time")

    def stop(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    # --------------------------------------------------------------- asking
    def complete(self, prompt: str, grammar: str = "", n_predict: int = 140,
                 stop: list[str] | None = None, temperature: float = 0.0,
                 timeout: float = 120.0) -> str:
        if not self.running:
            self.start()
        body = {"prompt": prompt, "n_predict": n_predict, "temperature": temperature,
                "stop": stop or ["<|im_end|>"], "cache_prompt": True, "stream": False}
        if grammar:
            body["grammar"] = grammar
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(f"{self.url}/completion", data=data,
                                     headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ServerError(f"the model server did not answer: {type(exc).__name__}") from exc
        self.requests += 1
        self.total_s += time.perf_counter() - t0
        return str(payload.get("content") or "")

    @property
    def startup_seconds(self) -> float:
        return round(time.time() - self.started_at, 2) if self.started_at else 0.0
