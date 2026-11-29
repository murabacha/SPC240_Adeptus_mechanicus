"""Fault handling, timestamped failure logging, and client retry helpers."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Tuple, Type, TypeVar

import Pyro5.errors

T = TypeVar("T")


def new_request_id() -> str:
    """Generate a unique request identifier for idempotent at-most-once calls."""
    return uuid.uuid4().hex


class FailureLogger:
    """Thread-safe timestamped failure log writer."""

    def __init__(self, log_path: str) -> None:
        self.log_path = log_path
        self._lock = threading.Lock()
        parent = Path(log_path).parent
        if str(parent) and str(parent) != ".":
            os.makedirs(parent, exist_ok=True)
        self._logger = logging.getLogger(f"kyu.failures.{id(self)}")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        if not self._logger.handlers:
            handler = logging.FileHandler(log_path, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._logger.addHandler(handler)

    def log_failure(
        self,
        component: str,
        operation: str,
        error: BaseException,
        detail: str = "",
    ) -> str:
        """Append a UTC-timestamped failure record and return the formatted line."""
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        line = (
            f"[{ts}] component={component} op={operation} "
            f"error={type(error).__name__}: {error}"
        )
        if detail:
            line += f" | {detail}"
        with self._lock:
            self._logger.info(line)
            for handler in self._logger.handlers:
                handler.flush()
        return line

    def close(self) -> None:
        """Close underlying file handlers."""
        with self._lock:
            for handler in list(self._logger.handlers):
                handler.close()
                self._logger.removeHandler(handler)


def call_with_retry(
    fn: Callable[[], T],
    *,
    operation: str,
    max_retries: int = 3,
    backoff_seconds: float = 0.2,
    failure_logger: Optional[FailureLogger] = None,
    component: str = "client",
    detail: str = "",
    retry_on: Tuple[Type[BaseException], ...] = (
        Pyro5.errors.CommunicationError,
        Pyro5.errors.TimeoutError,
        ConnectionError,
        TimeoutError,
        OSError,
    ),
) -> T:
    """Execute a remote Pyro5 call with bounded retries and failure logging.

    Domain errors (such as InvalidMarkError, StudentNotFoundError, UnauthorizedError)
    are NOT retried and propagate immediately.
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except retry_on as exc:
            if failure_logger is not None:
                failure_logger.log_failure(
                    component=component,
                    operation=operation,
                    error=exc,
                    detail=f"attempt={attempt}/{max_retries} {detail}".strip(),
                )
            if attempt >= max_retries:
                raise
            sleep_for = backoff_seconds * (2 ** (attempt - 1))
            time.sleep(sleep_for)
