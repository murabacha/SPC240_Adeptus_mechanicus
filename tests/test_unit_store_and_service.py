"""Unit tests for MarksStore, NotificationManager, and GradeServiceImpl (Section 7.2)."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from kyucampusgrade.faults import FailureLogger, new_request_id
from kyucampusgrade.models import (
    InvalidMarkError,
    StudentNotFoundError,
    UnauthorizedError,
)
from kyucampusgrade.notifier import NotificationManager
from kyucampusgrade.service import GradeServiceImpl
from kyucampusgrade.store import MarksStore


class FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class RecordingListener:
    def __init__(self, service: GradeServiceImpl | None = None, student_id: str = "") -> None:
        self.units: list[str] = []
        self.fetched: dict[str, int] = {}
        self.service = service
        self.student_id = student_id
        self.event = threading.Event()

    def markPublished(self, unit_code: str) -> None:
        if self.service is not None and self.student_id:
            self.fetched[unit_code] = self.service.getMark(self.student_id, unit_code)
        self.units.append(unit_code)
        self.event.set()


class FailingListener:
    def markPublished(self, unit_code: str) -> None:
        raise ConnectionError(f"Simulated unreachable student client for {unit_code}")


class TestMarksStoreAndService(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.tmp.name, "unit_failures.log")
        self.failure_logger = FailureLogger(self.log_path)
        self.clock = FakeClock()
        self.store = MarksStore()
        self.notifier = NotificationManager(
            max_workers=4,
            default_lease_seconds=60.0,
            failure_logger=self.failure_logger,
            clock=self.clock,
        )
        self.service = GradeServiceImpl(
            store=self.store,
            notifier=self.notifier,
            failure_logger=self.failure_logger,
        )

    def tearDown(self) -> None:
        self.service.shutdown()
        self.tmp.cleanup()

    def test_tc01_submit_and_get_mark_normal(self) -> None:
        receipt = self.service.submitMark("KYU001", "SPC2401", 78, request_id="req-1")
        self.assertTrue(receipt.applied)
        self.assertFalse(receipt.deduplicated)
        self.assertEqual(self.service.getMark("KYU001", "SPC2401"), 78)

    def test_tc02_invalid_mark_above_100_raises(self) -> None:
        with self.assertRaises(InvalidMarkError):
            self.service.submitMark("KYU001", "SPC2401", 150)

    def test_tc03_invalid_mark_negative_or_bool_raises(self) -> None:
        with self.assertRaises(InvalidMarkError):
            self.service.submitMark("KYU001", "SPC2401", -1)
        with self.assertRaises(InvalidMarkError):
            self.service.submitMark("KYU001", "SPC2401", True)  # type: ignore[arg-type]

    def test_tc04_unknown_student_raises(self) -> None:
        with self.assertRaises(StudentNotFoundError):
            self.service.getMark("KYU999", "SPC2401")

    def test_tc05_unauthorized_lecturer_rejected(self) -> None:
        with self.assertRaises(UnauthorizedError):
            self.service.submitMark("KYU001", "SPC2401", 70, lecturer_id="STU001")

    def test_tc06_request_id_deduplicates_retried_submit_mark(self) -> None:
        req_id = new_request_id()
        r1 = self.service.submitMark("KYU001", "SPC2401", 82, request_id=req_id)
        r2 = self.service.submitMark("KYU001", "SPC2401", 82, request_id=req_id)
        self.assertTrue(r1.applied)
        self.assertFalse(r1.deduplicated)
        self.assertFalse(r2.applied)
        self.assertTrue(r2.deduplicated)
        self.assertEqual(self.store.submitted_count, 1)

    def test_tc07_subscription_lease_expires_after_timeout(self) -> None:
        listener = RecordingListener()
        self.service.subscribe("KYU001", listener, unit_code="SPC2401", lease_seconds=30.0)
        self.assertEqual(self.notifier.active_count("SPC2401"), 1)
        self.clock.advance(31.0)
        self.assertEqual(self.notifier.active_count("SPC2401"), 0)
        notified = self.service.publishMarks("SPC2401")
        self.assertEqual(notified, 0)
        self.assertEqual(listener.units, [])

    def test_tc08_unsubscribe_stops_notifications(self) -> None:
        listener = RecordingListener()
        self.service.subscribe("KYU001", listener, unit_code="SPC2401", lease_seconds=60.0)
        self.assertTrue(self.service.unsubscribe("KYU001", "SPC2401"))
        notified = self.service.publishMarks("SPC2401")
        self.assertEqual(notified, 0)

    def test_tc09_unreachable_listener_removed_without_blocking_others(self) -> None:
        dead = FailingListener()
        healthy = RecordingListener()
        self.service.subscribe("KYU_DEAD", dead, unit_code="SPC2401", lease_seconds=60.0)
        self.service.subscribe("KYU_OK", healthy, unit_code="SPC2401", lease_seconds=60.0)

        scheduled = self.service.publishMarks("SPC2401")
        self.assertEqual(scheduled, 2)
        delivered = self.service.waitPendingNotifications(timeout=3.0)
        self.assertEqual(delivered, 1)
        self.assertEqual(healthy.units, ["SPC2401"])
        self.assertEqual(self.notifier.active_count("SPC2401"), 1)
        with open(self.log_path, "r", encoding="utf-8") as fh:
            log_text = fh.read()
        self.assertIn("student=KYU_DEAD", log_text)
        self.assertIn("action=removed", log_text)

    def test_tc10_callback_calling_get_mark_does_not_deadlock(self) -> None:
        self.service.submitMark("KYU001", "SPC2401", 91)
        listener = RecordingListener(service=self.service, student_id="KYU001")
        self.service.subscribe("KYU001", listener, unit_code="SPC2401", lease_seconds=60.0)
        self.service.publishMarks("SPC2401")
        self.assertTrue(listener.event.wait(timeout=3.0))
        self.assertEqual(listener.fetched.get("SPC2401"), 91)


if __name__ == "__main__":
    unittest.main(verbosity=2)
