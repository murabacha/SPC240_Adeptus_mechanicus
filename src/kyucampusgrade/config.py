"""Runtime configuration loader for KYUCampusGrade.

All network endpoints, timeouts, thread-pool sizes, and log destinations are
configured via environment variables or CLI flags with no hard-coded hosts or ports
inside service or client logic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw is not None and raw != "" else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw is not None and raw != "" else default


@dataclass(frozen=True)
class ServiceConfig:
    """Configuration values for the Name Server, GradeService daemon, and clients."""

    ns_host: str
    ns_port: int
    server_host: str
    server_port: int
    service_name: str
    server_workers: int
    notify_workers: int
    lease_seconds: float
    call_timeout_seconds: float
    max_retries: int
    retry_backoff_seconds: float
    failure_log_path: str

    @classmethod
    def from_env(cls) -> "ServiceConfig":
        """Build configuration from KYU_* environment variables."""
        return cls(
            ns_host=os.environ.get("KYU_NS_HOST", "127.0.0.1"),
            ns_port=_env_int("KYU_NS_PORT", 9090),
            server_host=os.environ.get("KYU_SERVER_HOST", "127.0.0.1"),
            server_port=_env_int("KYU_SERVER_PORT", 0),
            service_name=os.environ.get("KYU_SERVICE_NAME", "GradeService"),
            server_workers=_env_int("KYU_SERVER_WORKERS", 16),
            notify_workers=_env_int("KYU_NOTIFY_WORKERS", 20),
            lease_seconds=_env_float("KYU_LEASE_SECONDS", 300.0),
            call_timeout_seconds=_env_float("KYU_TIMEOUT_SECONDS", 2.5),
            max_retries=_env_int("KYU_MAX_RETRIES", 3),
            retry_backoff_seconds=_env_float("KYU_RETRY_BACKOFF", 0.2),
            failure_log_path=os.environ.get(
                "KYU_FAILURE_LOG", "evidence/failures.log"
            ),
        )
