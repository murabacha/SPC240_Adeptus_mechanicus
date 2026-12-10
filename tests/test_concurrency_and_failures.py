"""Concurrency and fault-handling tests (Section 7.3)."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import Pyro5.api
import Pyro5.errors

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from kyucampusgrade.faults import new_request_id
from kyucampusgrade.lecturer_client import LecturerClient
from kyucampusgrade.models import register_serializers
from kyucampusgrade.student_client import StudentClient
from tests.conftest_helpers import (
    find_free_port,
    start_nameserver_process,
    start_server_process,
    stop_process,
)


class TestConcurrencyAndFailures(unittest.TestCase):
    def setUp(self) -> None:
        register_serializers()
        self.ns_host = "127.0.0.1"
        self.ns_port = find_free_port()
        self.service_name = "GradeService"
        self.tmp = tempfile.TemporaryDirectory()
        self.failure_log = os.path.join(self.tmp.name, "concurrency_failures.log")
        self.ns_proc = start_nameserver_process(self.ns_host, self.ns_port)
        self.srv_proc = start_server_process(
            ns_host=self.ns_host,
            ns_port=self.ns_port,
            service_name=self.service_name,
            workers=16,
            notify_workers=16,
            failure_log=self.failure_log,
        )

    def tearDown(self) -> None:
        stop_process(self.srv_proc)
        stop_process(self.ns_proc)
        self.tmp.cleanup()

    def _lookup_uri(self) -> Pyro5.api.URI:
        ns = Pyro5.api.locate_ns(host=self.ns_host, port=self.ns_port)
        return ns.lookup(self.service_name)

    def test_tc12_25_concurrent_clients_no_lost_update_no_deadlock(self) -> None:
        num_clients = 25
        barrier = threading.Barrier(num_clients)
        student = StudentClient(
            student_id="KYU001",
            ns_host=self.ns_host,
            ns_port=self.ns_port,
            service_name=self.service_name,
            failure_log_path=self.failure_log,
            fetch_on_notify=True,
        )
        student.subscribe(unit_code="SPC2401", lease_seconds=60.0)

        def _worker(idx: int) -> tuple[str, int]:
            client = LecturerClient(
                lecturer_id=f"LEC{idx:03d}",
                ns_host=self.ns_host,
                ns_port=self.ns_port,
                service_name=self.service_name,
                failure_log_path=self.failure_log,
            )
            try:
                sid = f"KYU{idx:03d}"
                mark = 50 + (idx % 50)
                barrier.wait(timeout=5.0)
                receipt = client.submit_mark(sid, "SPC2401", mark)
                self.assertTrue(receipt.applied)
                return sid, mark
            finally:
                client.close()

        try:
            with ThreadPoolExecutor(max_workers=num_clients) as pool:
                results = list(pool.map(_worker, range(1, num_clients + 1)))

            with Pyro5.api.Proxy(self._lookup_uri()) as proxy:
                stats = proxy.getStats()
                self.assertEqual(stats["submitted_count"], num_clients)
                for sid, expected_mark in results:
                    self.assertEqual(proxy.getMark(sid, "SPC2401"), expected_mark)
                proxy.publishMarks("SPC2401")
                delivered = proxy.waitPendingNotifications(timeout=5.0)
                self.assertEqual(delivered, 1)

            self.assertTrue(student.listener.notify_event.wait(timeout=3.0))
            self.assertEqual(
                student.listener.fetched_marks.get("SPC2401"),
                results[0][1],
            )
        finally:
            student.close()

    def test_tc13_stop_server_mid_call_logs_failure(self) -> None:
        uri = self._lookup_uri()
        with Pyro5.api.Proxy(uri) as admin_proxy:
            admin_proxy.setArtificialDelay(0.8)

        lecturer = LecturerClient(
            lecturer_id="LEC001",
            ns_host=self.ns_host,
            ns_port=self.ns_port,
            service_name=self.service_name,
            timeout_seconds=0.5,
            max_retries=2,
            retry_backoff_seconds=0.05,
            failure_log_path=self.failure_log,
        )
        # Pre-resolve URI before killing server
        lecturer.resolve_uri()

        def _stop_soon() -> None:
            time.sleep(0.15)
            stop_process(self.srv_proc)
            self.srv_proc = None

        killer = threading.Thread(target=_stop_soon)
        killer.start()
        try:
            with self.assertRaises(Pyro5.errors.PyroError):
                lecturer.submit_mark("KYU001", "SPC2401", 80)
        finally:
            killer.join(timeout=5.0)
            lecturer.close()

        with open(self.failure_log, "r", encoding="utf-8") as fh:
            log_text = fh.read()
        self.assertIn("op=submitMark", log_text)

    def test_tc14_offline_subscribed_client_skipped_and_removed(self) -> None:
        live_stu = StudentClient(
            student_id="KYU_LIVE",
            ns_host=self.ns_host,
            ns_port=self.ns_port,
            service_name=self.service_name,
            failure_log_path=self.failure_log,
            fetch_on_notify=False,
        )
        dead_stu = StudentClient(
            student_id="KYU_DEAD",
            ns_host=self.ns_host,
            ns_port=self.ns_port,
            service_name=self.service_name,
            failure_log_path=self.failure_log,
            fetch_on_notify=False,
        )
        try:
            live_stu.subscribe(unit_code="SPC2401", lease_seconds=60.0)
            dead_stu.subscribe(unit_code="SPC2401", lease_seconds=60.0)
            # Take dead_stu offline before publishMarks
            dead_stu.stop_listener()

            with Pyro5.api.Proxy(self._lookup_uri()) as proxy:
                scheduled = proxy.publishMarks("SPC2401")
                self.assertEqual(scheduled, 2)
                delivered = proxy.waitPendingNotifications(timeout=5.0)
                self.assertEqual(delivered, 1)
                stats = proxy.getStats()
                self.assertEqual(stats["active_subscriptions"], 1)

            self.assertTrue(live_stu.listener.notify_event.wait(timeout=3.0))
            with open(self.failure_log, "r", encoding="utf-8") as fh:
                log_text = fh.read()
            self.assertIn("student=KYU_DEAD", log_text)
            self.assertIn("action=removed", log_text)
        finally:
            live_stu.close()
            dead_stu.close()

    def test_tc15_network_delay_timeout_retry_applies_at_most_once(self) -> None:
        uri = self._lookup_uri()
        with Pyro5.api.Proxy(uri) as admin_proxy:
            # Delay > client timeout so attempt 1 times out AFTER server starts/completes
            admin_proxy.setArtificialDelay(0.45)

        lecturer = LecturerClient(
            lecturer_id="LEC001",
            ns_host=self.ns_host,
            ns_port=self.ns_port,
            service_name=self.service_name,
            timeout_seconds=0.20,
            max_retries=3,
            retry_backoff_seconds=0.1,
            failure_log_path=self.failure_log,
        )
        req_id = new_request_id()

        def _clear_delay() -> None:
            time.sleep(0.55)
            with Pyro5.api.Proxy(uri) as p:
                p.setArtificialDelay(0.0)

        clearer = threading.Thread(target=_clear_delay)
        clearer.start()
        try:
            receipt = lecturer.submit_mark("KYU001", "SPC2401", 88, request_id=req_id)
            # Attempt 1 timed out while server still finished applying req_id;
            # Retry succeeded after delay cleared and was deduplicated!
            self.assertEqual(receipt.mark, 88)
            self.assertTrue(receipt.deduplicated)
            with Pyro5.api.Proxy(uri) as proxy:
                self.assertEqual(proxy.getMark("KYU001", "SPC2401"), 88)
                self.assertEqual(proxy.getStats()["submitted_count"], 1)
        finally:
            clearer.join(timeout=3.0)
            lecturer.close()

        with open(self.failure_log, "r", encoding="utf-8") as fh:
            log_text = fh.read()
        self.assertIn("op=submitMark", log_text)
        self.assertIn("TimeoutError", log_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
