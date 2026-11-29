"""Shared test utilities for spawning Pyro5 Name Server and GradeService processes."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Optional

import Pyro5.api

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"


def find_free_port() -> int:
    """Return an unused ephemeral TCP port on 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Build subprocess environment with src/ on PYTHONPATH."""
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{SRC_DIR}{os.pathsep}{existing}" if existing else str(SRC_DIR)
    )
    if extra:
        env.update(extra)
    return env


def start_nameserver_process(ns_host: str, ns_port: int) -> subprocess.Popen:
    """Spawn the Pyro5 Name Server in a separate OS process and wait until ready."""
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "kyucampusgrade.registry",
            "--ns-host",
            ns_host,
            "--ns-port",
            str(ns_port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=build_env(),
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"Name server exited prematurely: {out}")
        try:
            Pyro5.api.locate_ns(host=ns_host, port=ns_port)
            return proc
        except Exception:
            time.sleep(0.1)
    proc.terminate()
    raise TimeoutError("Timed out waiting for Pyro5 Name Server")


def start_server_process(
    *,
    ns_host: str,
    ns_port: int,
    server_host: str = "127.0.0.1",
    server_port: int = 0,
    service_name: str = "GradeService",
    workers: int = 16,
    notify_workers: int = 20,
    lease_seconds: float = 300.0,
    failure_log: str = "evidence/test_failures.log",
) -> subprocess.Popen:
    """Spawn GradeService server in a separate OS process and wait for NS registration."""
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "kyucampusgrade.server",
            "--ns-host",
            ns_host,
            "--ns-port",
            str(ns_port),
            "--host",
            server_host,
            "--port",
            str(server_port),
            "--service-name",
            service_name,
            "--workers",
            str(workers),
            "--notify-workers",
            str(notify_workers),
            "--lease-seconds",
            str(lease_seconds),
            "--failure-log",
            failure_log,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=build_env(),
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"Server exited prematurely: {out}")
        try:
            ns = Pyro5.api.locate_ns(host=ns_host, port=ns_port)
            uri = ns.lookup(service_name)
            with Pyro5.api.Proxy(uri) as p:
                if p.ping() == "pong":
                    return proc
        except Exception:
            time.sleep(0.1)
    proc.terminate()
    raise TimeoutError("Timed out waiting for GradeService server")


def stop_process(proc: Optional[subprocess.Popen]) -> str:
    """Terminate a spawned process gracefully and return captured output."""
    if proc is None:
        return ""
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                out, _ = proc.communicate(timeout=5.0)
                return out or ""
            except subprocess.TimeoutExpired:
                proc.kill()
        out, _ = proc.communicate()
        return out or ""
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
