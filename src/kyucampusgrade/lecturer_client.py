"""Lecturer client for KYUCampusGrade (Pyro5).

Supports submitting marks with idempotent request IDs, publishing marks,
bounded timeouts/retries, and timestamped failure logging.
"""

from __future__ import annotations

import argparse
from typing import Optional

import Pyro5.api
import Pyro5.errors

from .config import ServiceConfig
from .faults import FailureLogger, call_with_retry, new_request_id
from .models import SubmissionReceipt, register_serializers


class LecturerClient:
    """Client wrapper for lecturer operations against GradeService."""

    def __init__(
        self,
        *,
        lecturer_id: str = "LEC001",
        ns_host: str,
        ns_port: int,
        service_name: str,
        timeout_seconds: float = 2.5,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.2,
        failure_log_path: str = "evidence/failures.log",
    ) -> None:
        register_serializers()
        self.lecturer_id = lecturer_id
        self.ns_host = ns_host
        self.ns_port = ns_port
        self.service_name = service_name
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.failure_logger = FailureLogger(failure_log_path)
        self._uri: Optional[Pyro5.api.URI] = None

    def resolve_uri(self, refresh: bool = False) -> Pyro5.api.URI:
        """Look up GradeService URI from the Pyro5 Name Server."""
        if self._uri is None or refresh:
            def _lookup():
                ns = Pyro5.api.locate_ns(host=self.ns_host, port=self.ns_port)
                return ns.lookup(self.service_name)

            self._uri = call_with_retry(
                _lookup,
                operation="ns_lookup",
                max_retries=self.max_retries,
                backoff_seconds=self.retry_backoff_seconds,
                failure_logger=self.failure_logger,
                component=f"lecturer:{self.lecturer_id}",
            )
        return self._uri

    def _new_proxy(self) -> Pyro5.api.Proxy:
        uri = self.resolve_uri()
        proxy = Pyro5.api.Proxy(uri)
        proxy._pyroTimeout = self.timeout_seconds
        return proxy

    def submit_mark(
        self,
        student_id: str,
        unit_code: str,
        mark: int,
        request_id: Optional[str] = None,
    ) -> SubmissionReceipt:
        """Submit a mark with timeout + retry using a stable request ID."""
        req_id = request_id or new_request_id()

        def _invoke() -> SubmissionReceipt:
            with self._new_proxy() as proxy:
                return proxy.submitMark(
                    student_id,
                    unit_code,
                    mark,
                    req_id,
                    self.lecturer_id,
                )

        return call_with_retry(
            _invoke,
            operation="submitMark",
            max_retries=self.max_retries,
            backoff_seconds=self.retry_backoff_seconds,
            failure_logger=self.failure_logger,
            component=f"lecturer:{self.lecturer_id}",
            detail=f"student={student_id} unit={unit_code} req={req_id}",
        )

    def publish_marks(self, unit_code: str) -> int:
        """Publish marks for `unit_code` and trigger async student notifications."""
        def _invoke() -> int:
            with self._new_proxy() as proxy:
                return proxy.publishMarks(unit_code)

        return call_with_retry(
            _invoke,
            operation="publishMarks",
            max_retries=self.max_retries,
            backoff_seconds=self.retry_backoff_seconds,
            failure_logger=self.failure_logger,
            component=f"lecturer:{self.lecturer_id}",
            detail=f"unit={unit_code}",
        )

    def get_mark(self, student_id: str, unit_code: str) -> int:
        """Read a student's mark for verification."""
        def _invoke() -> int:
            with self._new_proxy() as proxy:
                return proxy.getMark(student_id, unit_code)

        return call_with_retry(
            _invoke,
            operation="getMark",
            max_retries=self.max_retries,
            backoff_seconds=self.retry_backoff_seconds,
            failure_logger=self.failure_logger,
            component=f"lecturer:{self.lecturer_id}",
            detail=f"student={student_id} unit={unit_code}",
        )

    def close(self) -> None:
        self.failure_logger.close()


def main(argv: list[str] | None = None) -> int:
    cfg = ServiceConfig.from_env()
    parser = argparse.ArgumentParser(description="KYUCampusGrade Lecturer Client")
    parser.add_argument("--ns-host", default=cfg.ns_host, help="Name server host")
    parser.add_argument("--ns-port", type=int, default=cfg.ns_port, help="Name server port")
    parser.add_argument("--service-name", default=cfg.service_name, help="Service name")
    parser.add_argument("--lecturer-id", default="LEC001", help="Lecturer ID")
    parser.add_argument("--timeout", type=float, default=cfg.call_timeout_seconds, help="RPC timeout")
    parser.add_argument("--retries", type=int, default=cfg.max_retries, help="Max retry attempts")
    parser.add_argument("--failure-log", default=cfg.failure_log_path, help="Failure log file")

    sub = parser.add_subparsers(dest="command", required=True)

    p_sub = sub.add_parser("submit", help="Submit a mark")
    p_sub.add_argument("student_id")
    p_sub.add_argument("unit_code")
    p_sub.add_argument("mark", type=int)
    p_sub.add_argument("--request-id", default=None)

    p_pub = sub.add_parser("publish", help="Publish marks for a unit")
    p_pub.add_argument("unit_code")

    p_get = sub.add_parser("get", help="Get a student's mark")
    p_get.add_argument("student_id")
    p_get.add_argument("unit_code")

    p_demo = sub.add_parser("demo", help="Submit sample marks and publish")
    p_demo.add_argument("--unit", default="SPC2401")

    args = parser.parse_args(argv)
    client = LecturerClient(
        lecturer_id=args.lecturer_id,
        ns_host=args.ns_host,
        ns_port=args.ns_port,
        service_name=args.service_name,
        timeout_seconds=args.timeout,
        max_retries=args.retries,
        retry_backoff_seconds=cfg.retry_backoff_seconds,
        failure_log_path=args.failure_log,
    )

    try:
        if args.command == "submit":
            receipt = client.submit_mark(
                args.student_id, args.unit_code, args.mark, request_id=args.request_id
            )
            print(f"[Lecturer] {receipt}", flush=True)
        elif args.command == "publish":
            notified = client.publish_marks(args.unit_code)
            print(
                f"[Lecturer] Published '{args.unit_code}'; scheduled {notified} notification(s).",
                flush=True,
            )
        elif args.command == "get":
            mark = client.get_mark(args.student_id, args.unit_code)
            print(f"[Lecturer] {args.student_id} {args.unit_code} = {mark}", flush=True)
        elif args.command == "demo":
            for sid, score in [("KYU001", 78), ("KYU002", 84)]:
                receipt = client.submit_mark(sid, args.unit, score)
                print(f"[Lecturer] Submitted: {receipt}", flush=True)
            notified = client.publish_marks(args.unit)
            print(
                f"[Lecturer] Published '{args.unit}'; scheduled {notified} notification(s).",
                flush=True,
            )
        return 0
    except Pyro5.errors.PyroError as exc:
        print(f"[Lecturer] Remote failure: {exc}", flush=True)
        return 1
    except Exception as exc:
        print(f"[Lecturer] Error: {type(exc).__name__}: {exc}", flush=True)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
