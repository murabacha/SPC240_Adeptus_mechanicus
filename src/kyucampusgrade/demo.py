"""End-to-end multi-process demonstration script for KYUCampusGrade.

Runs the Pyro5 Name Server, GradeService server, student clients, and lecturer
client across processes, demonstrating normal operations, async notifications,
unreachable listener eviction, and timeout-retry at-most-once deduplication.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import Pyro5.api

from .faults import new_request_id
from .lecturer_client import LecturerClient
from .student_client import StudentClient


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main() -> int:
    ns_host = "127.0.0.1"
    ns_port = _free_port()
    service_name = "GradeService"
    failure_log = "evidence/failures.log"
    Path("evidence").mkdir(parents=True, exist_ok=True)
    if os.path.exists(failure_log):
        os.remove(failure_log)

    env = os.environ.copy()
    src_path = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{env.get('PYTHONPATH', '')}".strip(os.pathsep)

    print("=== KYUCampusGrade End-to-End Pyro5 Demo ===", flush=True)
    ns_proc = subprocess.Popen(
        [sys.executable, "-m", "kyucampusgrade.registry", "--ns-host", ns_host, "--ns-port", str(ns_port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    srv_proc = None
    stu1 = None
    stu2 = None
    lec = None

    try:
        for _ in range(50):
            try:
                Pyro5.api.locate_ns(host=ns_host, port=ns_port)
                break
            except Exception:
                time.sleep(0.1)

        srv_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "kyucampusgrade.server",
                "--ns-host",
                ns_host,
                "--ns-port",
                str(ns_port),
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--service-name",
                service_name,
                "--workers",
                "8",
                "--notify-workers",
                "8",
                "--failure-log",
                failure_log,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        uri = None
        for _ in range(50):
            try:
                uri = Pyro5.api.locate_ns(host=ns_host, port=ns_port).lookup(service_name)
                with Pyro5.api.Proxy(uri) as p:
                    if p.ping() == "pong":
                        break
            except Exception:
                time.sleep(0.1)
        print(f"[Demo] Server registered at {uri}", flush=True)

        stu1 = StudentClient(
            student_id="KYU001",
            ns_host=ns_host,
            ns_port=ns_port,
            service_name=service_name,
            failure_log_path=failure_log,
            fetch_on_notify=True,
        )
        stu2 = StudentClient(
            student_id="KYU002",
            ns_host=ns_host,
            ns_port=ns_port,
            service_name=service_name,
            failure_log_path=failure_log,
            fetch_on_notify=True,
        )
        print("[Demo] Subscribing KYU001 and KYU002 (lease=120s)...", flush=True)
        print(" ", stu1.subscribe(unit_code="SPC2401", lease_seconds=120.0), flush=True)
        print(" ", stu2.subscribe(unit_code="SPC2401", lease_seconds=120.0), flush=True)

        lec = LecturerClient(
            lecturer_id="LEC001",
            ns_host=ns_host,
            ns_port=ns_port,
            service_name=service_name,
            timeout_seconds=0.25,
            max_retries=3,
            retry_backoff_seconds=0.1,
            failure_log_path=failure_log,
        )
        r1 = lec.submit_mark("KYU001", "SPC2401", 78)
        r2 = lec.submit_mark("KYU002", "SPC2401", 84)
        print(f"[Demo] Submitted KYU001: {r1}", flush=True)
        print(f"[Demo] Submitted KYU002: {r2}", flush=True)

        scheduled = lec.publish_marks("SPC2401")
        print(f"[Demo] Published SPC2401 -> {scheduled} notification(s) queued", flush=True)
        stu1.listener.notify_event.wait(timeout=3.0)
        stu2.listener.notify_event.wait(timeout=3.0)
        print(
            f"[Demo] Fetched marks via callback: KYU001={stu1.listener.fetched_marks}, "
            f"KYU002={stu2.listener.fetched_marks}",
            flush=True,
        )

        # Simulate KYU002 going offline before next publish
        print("[Demo] Taking KYU002 offline and re-publishing SPC2401...", flush=True)
        stu2.stop_listener()
        stu1.listener.notify_event.clear()
        lec.publish_marks("SPC2401")
        stu1.listener.notify_event.wait(timeout=3.0)
        time.sleep(0.3)
        with Pyro5.api.Proxy(uri) as admin:
            print(f"[Demo] Server stats after dead listener eviction: {admin.getStats()}", flush=True)

        # Simulate network delay -> client timeout -> retry with same request_id
        print("[Demo] Injecting 0.40s delay (client timeout 0.25s) to test at-most-once retry...", flush=True)
        with Pyro5.api.Proxy(uri) as admin:
            admin.setArtificialDelay(0.40)
        req_id = new_request_id()

        import threading

        def _clear():
            time.sleep(0.50)
            with Pyro5.api.Proxy(uri) as admin:
                admin.setArtificialDelay(0.0)

        t = threading.Thread(target=_clear)
        t.start()
        r3 = lec.submit_mark("KYU003", "SPC2401", 90, request_id=req_id)
        t.join()
        print(f"[Demo] Retried submitMark result: {r3}", flush=True)
        print(f"[Demo] KYU003 mark confirmed via getMark: {lec.get_mark('KYU003', 'SPC2401')}", flush=True)
        print(f"[Demo] Unsubscribing KYU001: {stu1.unsubscribe('SPC2401')}", flush=True)
    finally:
        for client in (stu1, stu2, lec):
            if client is not None:
                client.close()
        for proc in (srv_proc, ns_proc):
            if proc is not None:
                proc.terminate()
                try:
                    proc.communicate(timeout=3.0)
                except Exception:
                    proc.kill()
                if proc.stdout is not None:
                    proc.stdout.close()
    print("=== Demo complete ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
