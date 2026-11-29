"""Student client for KYUCampusGrade (Pyro5).

Hosts a local StudentListener callback daemon, subscribes with a lease,
fetches marks on notification (demonstrating deadlock-free callback -> getMark),
and supports unsubscribing cleanly.
"""

from __future__ import annotations

import argparse
import threading
import time
from typing import Callable, List, Optional

import Pyro5.api
import Pyro5.errors

from .config import ServiceConfig
from .faults import FailureLogger, call_with_retry
from .interfaces import StudentListener
from .models import register_serializers


@Pyro5.api.expose
class StudentListenerImpl(StudentListener):
    """Remote callback object hosted by a student client process."""

    def __init__(
        self,
        student_id: str,
        service_uri: Optional[Pyro5.api.URI] = None,
        fetch_on_notify: bool = True,
        timeout_seconds: float = 2.5,
        on_event: Optional[Callable[[str, Optional[int]], None]] = None,
    ) -> None:
        self.student_id = student_id
        self.service_uri = service_uri
        self.fetch_on_notify = fetch_on_notify
        self.timeout_seconds = timeout_seconds
        self.on_event = on_event
        self.received_units: List[str] = []
        self.fetched_marks: dict[str, int] = {}
        self.notify_event = threading.Event()
        self._lock = threading.Lock()

    def markPublished(self, unit_code: str) -> None:
        """Invoked remotely by GradeService notifier pool when marks are published."""
        fetched: Optional[int] = None
        if self.fetch_on_notify and self.service_uri is not None:
            try:
                with Pyro5.api.Proxy(self.service_uri) as proxy:
                    proxy._pyroTimeout = self.timeout_seconds
                    fetched = proxy.getMark(self.student_id, unit_code)
            except Exception as exc:
                print(
                    f"[Student:{self.student_id}] Callback getMark note for {unit_code}: {exc}",
                    flush=True,
                )

        with self._lock:
            self.received_units.append(unit_code)
            if fetched is not None:
                self.fetched_marks[unit_code] = fetched

        print(
            f"[Student:{self.student_id}] NOTIFICATION received: unit={unit_code}"
            + (f", mark={fetched}" if fetched is not None else ""),
            flush=True,
        )
        if self.on_event is not None:
            self.on_event(unit_code, fetched)
        self.notify_event.set()


class StudentClient:
    """Student client managing a background listener daemon and service calls."""

    def __init__(
        self,
        *,
        student_id: str,
        ns_host: str,
        ns_port: int,
        service_name: str,
        client_host: str = "127.0.0.1",
        client_port: int = 0,
        timeout_seconds: float = 2.5,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.2,
        failure_log_path: str = "evidence/failures.log",
        fetch_on_notify: bool = True,
    ) -> None:
        register_serializers()
        self.student_id = student_id
        self.ns_host = ns_host
        self.ns_port = ns_port
        self.service_name = service_name
        self.client_host = client_host
        self.client_port = client_port
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.failure_logger = FailureLogger(failure_log_path)

        self._service_uri: Optional[Pyro5.api.URI] = None
        self._daemon: Optional[Pyro5.api.Daemon] = None
        self._daemon_thread: Optional[threading.Thread] = None
        self._listener_uri: Optional[Pyro5.api.URI] = None
        self.listener = StudentListenerImpl(
            student_id=student_id,
            fetch_on_notify=fetch_on_notify,
            timeout_seconds=timeout_seconds,
        )

    def resolve_uri(self, refresh: bool = False) -> Pyro5.api.URI:
        """Resolve GradeService URI from the Pyro5 Name Server."""
        if self._service_uri is None or refresh:
            def _lookup():
                ns = Pyro5.api.locate_ns(host=self.ns_host, port=self.ns_port)
                return ns.lookup(self.service_name)

            self._service_uri = call_with_retry(
                _lookup,
                operation="ns_lookup",
                max_retries=self.max_retries,
                backoff_seconds=self.retry_backoff_seconds,
                failure_logger=self.failure_logger,
                component=f"student:{self.student_id}",
            )
            self.listener.service_uri = self._service_uri
        return self._service_uri

    def _new_proxy(self) -> Pyro5.api.Proxy:
        uri = self.resolve_uri()
        proxy = Pyro5.api.Proxy(uri)
        proxy._pyroTimeout = self.timeout_seconds
        return proxy

    def start_listener(self) -> Pyro5.api.URI:
        """Start the student's callback Pyro5 Daemon in a background thread."""
        if self._daemon is not None and self._listener_uri is not None:
            return self._listener_uri
        self.resolve_uri()
        self._daemon = Pyro5.api.Daemon(host=self.client_host, port=self.client_port)
        self._listener_uri = self._daemon.register(self.listener)
        self._daemon_thread = threading.Thread(
            target=self._daemon.requestLoop,
            name=f"student-listener-{self.student_id}",
            daemon=True,
        )
        self._daemon_thread.start()
        return self._listener_uri

    def stop_listener(self) -> None:
        """Shut down the local callback daemon (simulates client going offline)."""
        if self._daemon is not None:
            self._daemon.shutdown()
            if self._daemon_thread is not None:
                self._daemon_thread.join(timeout=2.0)
            self._daemon.close()
            self._daemon = None
            self._daemon_thread = None
            self._listener_uri = None

    def subscribe(self, unit_code: str = "*", lease_seconds: float = 300.0) -> dict:
        """Start listener daemon if needed and register leased subscription."""
        listener_uri = self.start_listener()

        def _invoke() -> dict:
            with self._new_proxy() as proxy:
                return proxy.subscribe(
                    self.student_id,
                    listener_uri,
                    unit_code,
                    lease_seconds,
                )

        return call_with_retry(
            _invoke,
            operation="subscribe",
            max_retries=self.max_retries,
            backoff_seconds=self.retry_backoff_seconds,
            failure_logger=self.failure_logger,
            component=f"student:{self.student_id}",
            detail=f"unit={unit_code} lease={lease_seconds}",
        )

    def unsubscribe(self, unit_code: str = "*") -> bool:
        """Unsubscribe from notifications."""
        def _invoke() -> bool:
            with self._new_proxy() as proxy:
                return proxy.unsubscribe(self.student_id, unit_code)

        return call_with_retry(
            _invoke,
            operation="unsubscribe",
            max_retries=self.max_retries,
            backoff_seconds=self.retry_backoff_seconds,
            failure_logger=self.failure_logger,
            component=f"student:{self.student_id}",
            detail=f"unit={unit_code}",
        )

    def get_mark(self, unit_code: str) -> int:
        """Pull mark for `(self.student_id, unit_code)`."""
        def _invoke() -> int:
            with self._new_proxy() as proxy:
                return proxy.getMark(self.student_id, unit_code)

        return call_with_retry(
            _invoke,
            operation="getMark",
            max_retries=self.max_retries,
            backoff_seconds=self.retry_backoff_seconds,
            failure_logger=self.failure_logger,
            component=f"student:{self.student_id}",
            detail=f"unit={unit_code}",
        )

    def close(self) -> None:
        self.stop_listener()
        self.failure_logger.close()


def main(argv: list[str] | None = None) -> int:
    cfg = ServiceConfig.from_env()
    parser = argparse.ArgumentParser(description="KYUCampusGrade Student Client")
    parser.add_argument("--ns-host", default=cfg.ns_host, help="Name server host")
    parser.add_argument("--ns-port", type=int, default=cfg.ns_port, help="Name server port")
    parser.add_argument("--service-name", default=cfg.service_name, help="Service name")
    parser.add_argument("--host", default=cfg.server_host, help="Local callback bind host")
    parser.add_argument("--port", type=int, default=0, help="Local callback bind port")
    parser.add_argument("--student-id", default="KYU001", help="Student ID")
    parser.add_argument("--unit", default="SPC2401", help="Unit code to subscribe/query")
    parser.add_argument("--lease-seconds", type=float, default=cfg.lease_seconds, help="Subscription lease")
    parser.add_argument("--timeout", type=float, default=cfg.call_timeout_seconds, help="RPC timeout")
    parser.add_argument("--retries", type=int, default=cfg.max_retries, help="Max retries")
    parser.add_argument("--failure-log", default=cfg.failure_log_path, help="Failure log path")

    sub = parser.add_subparsers(dest="command", required=True)

    p_get = sub.add_parser("get", help="Fetch mark for unit")
    p_get.add_argument("unit_code")

    p_listen = sub.add_parser("listen", help="Subscribe and wait for notification")
    p_listen.add_argument("--wait-seconds", type=float, default=15.0)
    p_listen.add_argument("--no-fetch", action="store_true")

    args = parser.parse_args(argv)
    client = StudentClient(
        student_id=args.student_id,
        ns_host=args.ns_host,
        ns_port=args.ns_port,
        service_name=args.service_name,
        client_host=args.host,
        client_port=args.port,
        timeout_seconds=args.timeout,
        max_retries=args.retries,
        retry_backoff_seconds=cfg.retry_backoff_seconds,
        failure_log_path=args.failure_log,
        fetch_on_notify=(not getattr(args, "no_fetch", False)),
    )

    try:
        if args.command == "get":
            mark = client.get_mark(args.unit_code)
            print(f"[Student:{args.student_id}] {args.unit_code} = {mark}", flush=True)
        elif args.command == "listen":
            res = client.subscribe(unit_code=args.unit, lease_seconds=args.lease_seconds)
            print(f"[Student:{args.student_id}] Subscribed: {res}", flush=True)
            deadline = time.monotonic() + args.wait_seconds
            while time.monotonic() < deadline:
                if client.listener.notify_event.wait(timeout=0.5):
                    break
            try:
                client.unsubscribe(unit_code=args.unit)
                print(f"[Student:{args.student_id}] Unsubscribed from {args.unit}.", flush=True)
            except Exception:
                pass
        return 0
    except Pyro5.errors.PyroError as exc:
        print(f"[Student:{args.student_id}] Remote failure: {exc}", flush=True)
        return 1
    except Exception as exc:
        print(f"[Student:{args.student_id}] Error: {type(exc).__name__}: {exc}", flush=True)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
