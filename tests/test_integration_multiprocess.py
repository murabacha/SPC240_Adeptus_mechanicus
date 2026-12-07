"""Multi-process integration test: Name Server + Server + Lecturer + Student (Section 7.2)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tests.conftest_helpers import (
    build_env,
    find_free_port,
    start_nameserver_process,
    start_server_process,
    stop_process,
)


class TestMultiProcessIntegration(unittest.TestCase):
    def test_tc11_separate_processes_submit_publish_and_notify(self) -> None:
        ns_host = "127.0.0.1"
        ns_port = find_free_port()
        service_name = "GradeService"
        tmp = tempfile.TemporaryDirectory()
        failure_log = os.path.join(tmp.name, "integration_failures.log")

        ns_proc = None
        srv_proc = None
        stu_proc = None
        try:
            ns_proc = start_nameserver_process(ns_host, ns_port)
            srv_proc = start_server_process(
                ns_host=ns_host,
                ns_port=ns_port,
                service_name=service_name,
                workers=8,
                notify_workers=8,
                failure_log=failure_log,
            )

            # Start student client in a separate OS process
            stu_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "kyucampusgrade.student_client",
                    "--ns-host",
                    ns_host,
                    "--ns-port",
                    str(ns_port),
                    "--service-name",
                    service_name,
                    "--student-id",
                    "KYU001",
                    "--unit",
                    "SPC2401",
                    "--lease-seconds",
                    "60",
                    "--failure-log",
                    failure_log,
                    "listen",
                    "--wait-seconds",
                    "10",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=build_env(),
            )

            # Wait until student prints Subscribed before lecturer publishes
            subscribed = False
            stu_lines: list[str] = []
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline and stu_proc.stdout is not None:
                line = stu_proc.stdout.readline()
                if line:
                    stu_lines.append(line)
                    if "Subscribed:" in line:
                        subscribed = True
                        break
            self.assertTrue(subscribed, f"Student did not subscribe: {''.join(stu_lines)}")

            # Run lecturer client in another separate OS process
            lec_res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "kyucampusgrade.lecturer_client",
                    "--ns-host",
                    ns_host,
                    "--ns-port",
                    str(ns_port),
                    "--service-name",
                    service_name,
                    "--failure-log",
                    failure_log,
                    "demo",
                    "--unit",
                    "SPC2401",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                env=build_env(),
            )
            self.assertEqual(lec_res.returncode, 0, f"Lecturer failed: {lec_res.stdout}\n{lec_res.stderr}")
            self.assertIn("Published 'SPC2401'", lec_res.stdout)

            # Wait for student process to receive notification, fetch mark, and exit
            stu_rem, _ = stu_proc.communicate(timeout=10)
            stu_output = "".join(stu_lines) + (stu_rem or "")
            self.assertEqual(stu_proc.returncode, 0, f"Student failed: {stu_output}")
            self.assertIn("NOTIFICATION received: unit=SPC2401, mark=78", stu_output)
        finally:
            stop_process(stu_proc)
            stop_process(srv_proc)
            stop_process(ns_proc)
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
