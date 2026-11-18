"""Pyro5 Name Server (registry) runner for KYUCampusGrade."""

from __future__ import annotations

import argparse
import signal
import sys

import Pyro5.nameserver

from .config import ServiceConfig


def main(argv: list[str] | None = None) -> int:
    cfg = ServiceConfig.from_env()
    parser = argparse.ArgumentParser(
        description="Start the Pyro5 Name Server registry for KYUCampusGrade."
    )
    parser.add_argument("--ns-host", default=cfg.ns_host, help="Name server bind host")
    parser.add_argument(
        "--ns-port", type=int, default=cfg.ns_port, help="Name server bind port"
    )
    args = parser.parse_args(argv)

    def _handle_signal(signum, frame):
        sys.exit(0)

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    print(f"[Registry] Starting Pyro5 Name Server on {args.ns_host}:{args.ns_port}", flush=True)
    Pyro5.nameserver.start_ns_loop(host=args.ns_host, port=args.ns_port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
