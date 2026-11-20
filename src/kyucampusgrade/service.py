"""Pyro5 remote GradeService implementation for KYUCampusGrade."""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Dict, List, Optional

import Pyro5.api

from .config import ServiceConfig
from .faults import FailureLogger
from .interfaces import GradeService
from .models import EventType, MarkRecord, SubmissionReceipt, register_serializers
from .notifier import NotificationManager
from .store import MarksStore


@Pyro5.api.expose
@Pyro5.api.behavior(instance_mode="single")
class GradeServiceImpl(GradeService):
    """Thread-safe Pyro5 remote object implementing KYUCampusGrade operations."""

    def __init__(
        self,
        store: Optional[MarksStore] = None,
        notifier: Optional[NotificationManager] = None,
        failure_logger: Optional[FailureLogger] = None,
        config: Optional[ServiceConfig] = None,
    ) -> None:
        register_serializers()
        self.config = config or ServiceConfig.from_env()
        self.failure_logger = failure_logger or FailureLogger(
            self.config.failure_log_path
        )
        self.store = store or MarksStore()
        self.notifier = notifier or NotificationManager(
            max_workers=self.config.notify_workers,
            default_lease_seconds=self.config.lease_seconds,
            callback_timeout_seconds=self.config.call_timeout_seconds,
            failure_logger=self.failure_logger,
        )
        self._worker_pool = ThreadPoolExecutor(
            max_workers=max(1, self.config.server_workers),
            thread_name_prefix="kyu-worker",
        )
        self._artificial_delay: float = 0.0
        self._delay_lock = threading.Lock()
        self._last_notify_futures: List[Future] = []

    def ping(self) -> str:
        """Health check endpoint."""
        return "pong"

    def setArtificialDelay(self, seconds: float) -> float:
        """Configure optional server-side processing delay for fault/timeout tests."""
        with self._delay_lock:
            self._artificial_delay = max(0.0, float(seconds))
            return self._artificial_delay

    def _maybe_delay(self) -> None:
        with self._delay_lock:
            delay = self._artificial_delay
        if delay > 0:
            time.sleep(delay)

    def submitMark(
        self,
        student_id: str,
        unit_code: str,
        mark: int,
        request_id: Optional[str] = None,
        lecturer_id: str = "LEC001",
    ) -> SubmissionReceipt:
        """Submit or update a student mark with validation and request-ID deduplication."""
        def _task() -> SubmissionReceipt:
            self._maybe_delay()
            return self.store.submit_mark(
                student_id=student_id,
                unit_code=unit_code,
                mark=mark,
                request_id=request_id,
                lecturer_id=lecturer_id,
            )

        return self._worker_pool.submit(_task).result()

    def getMark(self, student_id: str, unit_code: str) -> int:
        """Return stored integer mark for `(student_id, unit_code)`."""
        def _task() -> int:
            self._maybe_delay()
            return self.store.get_mark(student_id, unit_code)

        return self._worker_pool.submit(_task).result()

    def getMarkRecord(self, student_id: str, unit_code: str) -> MarkRecord:
        """Return full serializable MarkRecord for `(student_id, unit_code)`."""
        records = self.store.list_unit_marks(unit_code)
        for rec in records:
            if rec.student_id == student_id.strip():
                return rec
        # Reuse store.get_mark to raise StudentNotFoundError consistently.
        self.store.get_mark(student_id, unit_code)
        raise AssertionError("Unreachable")

    def publishMarks(self, unit_code: str) -> int:
        """Mark unit published and dispatch callbacks from a separate thread pool."""
        self._maybe_delay()
        self.store.mark_unit_published(unit_code)
        futures = self.notifier.notify_unit(
            unit_code, event_type=EventType.MARKS_PUBLISHED
        )
        self._last_notify_futures = futures
        return len(futures)

    def subscribe(
        self,
        student_id: str,
        listener: Any,
        unit_code: str = "*",
        lease_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Subscribe a StudentListener remote reference with a lease."""
        return self.notifier.subscribe(
            student_id=student_id,
            listener=listener,
            unit_code=unit_code,
            lease_seconds=lease_seconds,
        )

    def unsubscribe(self, student_id: str, unit_code: str = "*") -> bool:
        """Unsubscribe a student listener."""
        return self.notifier.unsubscribe(student_id=student_id, unit_code=unit_code)

    def getStats(self) -> Dict[str, Any]:
        """Return server telemetry for testing and evaluation."""
        return {
            "submitted_count": self.store.submitted_count,
            "active_subscriptions": self.notifier.active_count(),
            "event_history_count": len(self.notifier.event_history),
        }

    def waitPendingNotifications(self, timeout: Optional[float] = 5.0) -> int:
        """Wait for the most recent publishMarks notification futures (test helper)."""
        completed = 0
        for fut in list(self._last_notify_futures):
            try:
                if fut.result(timeout=timeout):
                    completed += 1
            except Exception:
                pass
        return completed

    def shutdown(self) -> None:
        """Release internal thread pools and failure logger handles."""
        self._worker_pool.shutdown(wait=True)
        self.notifier.shutdown(wait=True)
        self.failure_logger.close()
