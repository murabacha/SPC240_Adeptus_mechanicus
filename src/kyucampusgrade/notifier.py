"""Lease-based asynchronous notification manager for KYUCampusGrade.

Key concurrency invariant (fix for Section 4.2 deadlock):
`notify_unit()` acquires `_lock` only to prune expired leases and snapshot
matching listener targets, then releases `_lock` BEFORE dispatching any
remote `markPublished()` callback via a dedicated ThreadPoolExecutor.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import Pyro5.api
import Pyro5.errors

from .faults import FailureLogger
from .models import EventType, GradeEvent


@dataclass
class SubscriptionEntry:
    """Active leased listener registration for a student and unit."""

    student_id: str
    unit_code: str
    listener_target: Any  # Pyro URI string or in-process listener for unit tests
    expires_at: float


class NotificationManager:
    """Manages leased student subscriptions and offloads callbacks to a worker pool."""

    def __init__(
        self,
        *,
        max_workers: int = 20,
        default_lease_seconds: float = 300.0,
        callback_timeout_seconds: float = 2.0,
        failure_logger: Optional[FailureLogger] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._subscriptions: Dict[Tuple[str, str], SubscriptionEntry] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="kyu-notifier",
        )
        self.default_lease_seconds = default_lease_seconds
        self.callback_timeout_seconds = callback_timeout_seconds
        self.failure_logger = failure_logger
        self._clock = clock
        self.event_history: List[GradeEvent] = []

    @staticmethod
    def _extract_target(listener: Any) -> Any:
        if isinstance(listener, Pyro5.api.Proxy):
            return str(listener._pyroUri)
        if isinstance(listener, Pyro5.api.URI):
            return str(listener)
        return listener

    def subscribe(
        self,
        student_id: str,
        listener: Any,
        unit_code: str = "*",
        lease_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Register or renew a leased subscription for `(student_id, unit_code)`."""
        lease = (
            float(lease_seconds)
            if lease_seconds is not None
            else self.default_lease_seconds
        )
        if lease <= 0:
            raise ValueError("lease_seconds must be positive.")
        sid = student_id.strip()
        unit = (unit_code or "*").strip()
        target = self._extract_target(listener)
        expires_at = self._clock() + lease

        with self._lock:
            self._prune_expired_locked()
            self._subscriptions[(sid, unit)] = SubscriptionEntry(
                student_id=sid,
                unit_code=unit,
                listener_target=target,
                expires_at=expires_at,
            )
        return {
            "student_id": sid,
            "unit_code": unit,
            "lease_seconds": lease,
            "subscribed": True,
        }

    def unsubscribe(self, student_id: str, unit_code: str = "*") -> bool:
        """Remove a specific `(student_id, unit_code)` subscription, or all if `*`."""
        sid = student_id.strip()
        unit = (unit_code or "*").strip()
        removed = False
        with self._lock:
            if unit == "*":
                keys = [k for k in self._subscriptions if k[0] == sid]
                for key in keys:
                    del self._subscriptions[key]
                    removed = True
            else:
                if (sid, unit) in self._subscriptions:
                    del self._subscriptions[(sid, unit)]
                    removed = True
        return removed

    def _prune_expired_locked(self) -> int:
        now = self._clock()
        expired_keys = [
            key
            for key, entry in self._subscriptions.items()
            if entry.expires_at <= now
        ]
        for key in expired_keys:
            entry = self._subscriptions.pop(key)
            self.event_history.append(
                GradeEvent(
                    event_type=EventType.SUBSCRIPTION_EXPIRED.value,
                    unit_code=entry.unit_code,
                    timestamp=time.time(),
                    message=f"Lease expired for student {entry.student_id}",
                )
            )
        return len(expired_keys)

    def prune_expired(self) -> int:
        """Public helper to purge expired subscriptions and return removed count."""
        with self._lock:
            return self._prune_expired_locked()

    def active_count(self, unit_code: Optional[str] = None) -> int:
        """Return count of active non-expired subscriptions."""
        with self._lock:
            self._prune_expired_locked()
            if unit_code is None:
                return len(self._subscriptions)
            return sum(
                1
                for (_, u) in self._subscriptions
                if u in (unit_code, "*")
            )

    def _deliver_one(self, key: Tuple[str, str], entry: SubscriptionEntry, unit_code: str) -> bool:
        target = entry.listener_target
        try:
            if isinstance(target, str):
                with Pyro5.api.Proxy(target) as proxy:
                    proxy._pyroTimeout = self.callback_timeout_seconds
                    proxy.markPublished(unit_code)
            else:
                target.markPublished(unit_code)
            return True
        except Exception as exc:
            if self.failure_logger is not None:
                self.failure_logger.log_failure(
                    component="notifier",
                    operation="markPublished",
                    error=exc,
                    detail=f"student={entry.student_id} unit={unit_code} action=removed",
                )
            with self._lock:
                current = self._subscriptions.get(key)
                if current is entry:
                    del self._subscriptions[key]
            return False

    def notify_unit(
        self,
        unit_code: str,
        *,
        event_type: EventType = EventType.MARKS_PUBLISHED,
    ) -> List[Future]:
        """Snapshot active subscribers under lock, release lock, and dispatch async callbacks."""
        unit = unit_code.strip()
        with self._lock:
            self._prune_expired_locked()
            targets = [
                (key, entry)
                for key, entry in self._subscriptions.items()
                if key[1] in (unit, "*")
            ]
            self.event_history.append(
                GradeEvent(
                    event_type=event_type.value,
                    unit_code=unit,
                    timestamp=time.time(),
                    message=f"Dispatched {len(targets)} notifications",
                )
            )

        # Lock is released here: remote callbacks NEVER hold NotificationManager._lock
        # or MarksStore._lock, preventing Section 4.2 callback->getMark deadlock.
        futures: List[Future] = []
        for key, entry in targets:
            futures.append(self._executor.submit(self._deliver_one, key, entry, unit))
        return futures

    def shutdown(self, wait: bool = True) -> None:
        """Shut down the notification thread pool."""
        self._executor.shutdown(wait=wait)
