"""Pyro5 GradeService server daemon runner for KYUCampusGrade."""

from __future__ import annotations

import argparse
import signal
import sys
import threading

import Pyro5
import Pyro5.api
import Pyro5.errors

from .config import ServiceConfig
from .faults import FailureLogger, call_with_retry
from .models import register_serializers
from .service import GradeServiceImpl


def run_server(
    *,
    ns_host: str,
    ns_port: int,
    server_host: str,
    server_port: int,
    service_name: str,
    server_workers: int,
    notify_workers: int,
    lease_seconds: float,
    failure_log: str,
    stop_event: threading.Event | None = None,
) -> None:
    """Start the Pyro5 Daemon, bind GradeService in Name Server, and serve requests."""
    register_serializers()
    Pyro5.config.SERVERTYPE = "thread"
    Pyro5.config.THREADPOOL_SIZE = max(64, server_workers)
    Pyro5.config.THREADPOOL_SIZE_MIN = min(
        Pyro5.config.THREADPOOL_SIZE_MIN, Pyro5.config.THREADPOOL_SIZE
    )

    cfg = ServiceConfig(
        ns_host=ns_host,
        ns_port=ns_port,
        server_host=server_host,
        server_port=server_port,
        service_name=service_name,
        server_workers=server_workers,
        notify_workers=notify_workers,
        lease_seconds=lease_seconds,
        call_timeout_seconds=ServiceConfig.from_env().call_timeout_seconds,
        max_retries=ServiceConfig.from_env().max_retries,
        retry_backoff_seconds=ServiceConfig.from_env().retry_backoff_seconds,
        failure_log_path=failure_log,
    )

    failure_logger = FailureLogger(failure_log)
    service = GradeServiceImpl(failure_logger=failure_logger, config=cfg)

    with Pyro5.api.Daemon(host=server_host, port=server_port) as daemon:
        uri = daemon.register(service, objectId=service_name)
        try:
            ns = call_with_retry(
                lambda: Pyro5.api.locate_ns(host=ns_host, port=ns_port),
                operation="locate_ns",
                max_retries=5,
                backoff_seconds=0.2,
                failure_logger=failure_logger,
                component="server",
            )
            ns.register(service_name, uri)
        except Exception as exc:
            failure_logger.log_failure(
                component="server",
                operation="register_ns",
                error=exc,
                detail=f"ns={ns_host}:{ns_port} service={service_name}",
            )
            service.shutdown()
            raise

        print(
            f"[Server] GradeService ready at {uri} | "
            f"registered as '{service_name}' on {ns_host}:{ns_port} | "
            f"workers={server_workers}, notify_workers={notify_workers}",
            flush=True,
        )

        if stop_event is not None:
            daemon.requestLoop(loopCondition=lambda: not stop_event.is_set())
        else:
            daemon.requestLoop()

        try:
            ns = Pyro5.api.locate_ns(host=ns_host, port=ns_port)
            ns.remove(service_name)
        except Pyro5.errors.PyroError:
            pass
        service.shutdown()


def main(argv: list[str] | None = None) -> int:
    cfg = ServiceConfig.from_env()
    parser = argparse.ArgumentParser(description="Run the KYUCampusGrade Pyro5 server.")
    parser.add_argument("--ns-host", default=cfg.ns_host, help="Name server host")
    parser.add_argument("--ns-port", type=int, default=cfg.ns_port, help="Name server port")
    parser.add_argument("--host", default=cfg.server_host, help="Server bind host")
    parser.add_argument("--port", type=int, default=cfg.server_port, help="Server bind port (0=auto)")
    parser.add_argument("--service-name", default=cfg.service_name, help="Registry service name")
    parser.add_argument("--workers", type=int, default=cfg.server_workers, help="Server worker pool size")
    parser.add_argument("--notify-workers", type=int, default=cfg.notify_workers, help="Notifier pool size")
    parser.add_argument("--lease-seconds", type=float, default=cfg.lease_seconds, help="Default subscription lease")
    parser.add_argument("--failure-log", default=cfg.failure_log_path, help="Timestamped failure log path")
    args = parser.parse_args(argv)

    stop_event = threading.Event()

    def _stop(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    run_server(
        ns_host=args.ns_host,
        ns_port=args.ns_port,
        server_host=args.host,
        server_port=args.port,
        service_name=args.service_name,
        server_workers=args.workers,
        notify_workers=args.notify_workers,
        lease_seconds=args.lease_seconds,
        failure_log=args.failure_log,
        stop_event=stop_event,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
