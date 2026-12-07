"""Performance benchmark for Section 7.4: Local vs Remote and 1..16 worker threads.

Measures mean latency (ms) and throughput (req/s) for:
1. Local direct call vs Remote Pyro5 call
2. Remote Pyro5 calls across 1, 2, 4, 8, and 16 worker threads (both fast RPC
   and simulated 4 ms CPU + 6 ms I/O wait workload matching Section 4.3).

Outputs CSV, summary text, and SVG plots into `evidence/`.
"""

from __future__ import annotations

import argparse
import csv
import os
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Tuple

import Pyro5.api

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "src"))

from kyucampusgrade.faults import FailureLogger
from kyucampusgrade.models import register_serializers
from kyucampusgrade.notifier import NotificationManager
from kyucampusgrade.service import GradeServiceImpl
from kyucampusgrade.store import MarksStore
from tests.conftest_helpers import (
    find_free_port,
    start_nameserver_process,
    start_server_process,
    stop_process,
)


def measure_local_vs_remote(
    ns_host: str,
    ns_port: int,
    service_name: str,
    iterations: int = 500,
) -> List[Dict[str, float | str]]:
    """Measure sequential mean latency and throughput for local vs remote getMark."""
    register_serializers()
    tmp = tempfile.TemporaryDirectory()
    try:
        fl = FailureLogger(os.path.join(tmp.name, "bench_local.log"))
        store = MarksStore()
        notifier = NotificationManager(max_workers=4, failure_logger=fl)
        local_svc = GradeServiceImpl(store=store, notifier=notifier, failure_logger=fl)
        local_svc.submitMark("KYU001", "SPC2401", 78)

        # Warmup local
        for _ in range(50):
            local_svc.getMark("KYU001", "SPC2401")

        local_latencies_ms: List[float] = []
        t0 = time.perf_counter()
        for _ in range(iterations):
            s = time.perf_counter()
            val = local_svc.getMark("KYU001", "SPC2401")
            e = time.perf_counter()
            assert val == 78
            local_latencies_ms.append((e - s) * 1000.0)
        local_total = time.perf_counter() - t0
        local_svc.shutdown()
    finally:
        tmp.cleanup()

    ns = Pyro5.api.locate_ns(host=ns_host, port=ns_port)
    uri = ns.lookup(service_name)
    remote_latencies_ms: List[float] = []
    with Pyro5.api.Proxy(uri) as proxy:
        proxy.submitMark("KYU001", "SPC2401", 78)
        for _ in range(30):
            proxy.getMark("KYU001", "SPC2401")

        t0 = time.perf_counter()
        for _ in range(iterations):
            s = time.perf_counter()
            val = proxy.getMark("KYU001", "SPC2401")
            e = time.perf_counter()
            assert val == 78
            remote_latencies_ms.append((e - s) * 1000.0)
        remote_total = time.perf_counter() - t0

    return [
        {
            "scenario": "local_call",
            "workers": 1,
            "requests": iterations,
            "mean_latency_ms": statistics.mean(local_latencies_ms),
            "p95_latency_ms": statistics.quantiles(local_latencies_ms, n=20)[18],
            "throughput_rps": iterations / local_total,
        },
        {
            "scenario": "remote_call_sequential",
            "workers": 1,
            "requests": iterations,
            "mean_latency_ms": statistics.mean(remote_latencies_ms),
            "p95_latency_ms": statistics.quantiles(remote_latencies_ms, n=20)[18],
            "throughput_rps": iterations / remote_total,
        },
    ]


def measure_worker_scaling(
    ns_host: str,
    ns_port: int,
    worker_counts: Tuple[int, ...] = (1, 2, 4, 8, 16),
    client_concurrency: int = 16,
    requests_per_run: int = 400,
    io_delay_seconds: float = 0.0,
    scenario_prefix: str = "remote_rpc",
) -> List[Dict[str, float | str]]:
    """Measure remote throughput & mean latency for 1, 2, 4, 8, 16 server workers."""
    results: List[Dict[str, float | str]] = []
    tmp = tempfile.TemporaryDirectory()
    try:
        for workers in worker_counts:
            service_name = f"GradeServiceBench_{scenario_prefix}_{workers}"
            failure_log = os.path.join(tmp.name, f"bench_{workers}.log")
            srv_proc = start_server_process(
                ns_host=ns_host,
                ns_port=ns_port,
                service_name=service_name,
                workers=workers,
                notify_workers=4,
                failure_log=failure_log,
            )
            try:
                ns = Pyro5.api.locate_ns(host=ns_host, port=ns_port)
                uri = ns.lookup(service_name)
                with Pyro5.api.Proxy(uri) as setup_proxy:
                    setup_proxy.submitMark("KYU001", "SPC2401", 78)
                    if io_delay_seconds > 0:
                        setup_proxy.setArtificialDelay(io_delay_seconds)

                latencies_ms: List[float] = []
                lat_lock = threading.Lock()
                per_client = requests_per_run // client_concurrency
                total_requests = per_client * client_concurrency

                def _client_task() -> None:
                    local_lats: List[float] = []
                    with Pyro5.api.Proxy(uri) as p:
                        # Warmup connection
                        p.getMark("KYU001", "SPC2401")
                        for _ in range(per_client):
                            s = time.perf_counter()
                            val = p.getMark("KYU001", "SPC2401")
                            e = time.perf_counter()
                            assert val == 78
                            local_lats.append((e - s) * 1000.0)
                    with lat_lock:
                        latencies_ms.extend(local_lats)

                t0 = time.perf_counter()
                with ThreadPoolExecutor(max_workers=client_concurrency) as pool:
                    futs = [pool.submit(_client_task) for _ in range(client_concurrency)]
                    for fut in futs:
                        fut.result()
                elapsed = time.perf_counter() - t0

                results.append(
                    {
                        "scenario": scenario_prefix,
                        "workers": workers,
                        "requests": total_requests,
                        "mean_latency_ms": statistics.mean(latencies_ms),
                        "p95_latency_ms": statistics.quantiles(latencies_ms, n=20)[18],
                        "throughput_rps": total_requests / elapsed,
                    }
                )
            finally:
                stop_process(srv_proc)
    finally:
        tmp.cleanup()
    return results


def write_svg_bar_comparison(
    out_svg: Path,
    title: str,
    labels: List[str],
    latencies: List[float],
    throughputs: List[float],
) -> None:
    """Write a crisp dual-panel SVG chart (Mean Latency & Throughput)."""
    w, h = 900, 400
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{w//2}" y="30" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="18" font-weight="bold" fill="#1e293b">{title}</text>',
    ]

    def _panel(x0: int, panel_title: str, values: List[float], unit: str, color: str) -> None:
        pw, ph = 370, 260
        y0 = 75
        max_v = max(values) * 1.18 if max(values) > 0 else 1.0
        svg.append(
            f'<text x="{x0 + pw//2}" y="{y0 - 14}" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="14" font-weight="bold" fill="#334155">{panel_title}</text>'
        )
        svg.append(
            f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y0+ph}" stroke="#64748b" stroke-width="1.5"/>'
        )
        svg.append(
            f'<line x1="{x0}" y1="{y0+ph}" x2="{x0+pw}" y2="{y0+ph}" stroke="#64748b" stroke-width="1.5"/>'
        )
        for tick in range(5):
            val = max_v * tick / 4.0
            ty = y0 + ph - (ph * tick / 4.0)
            svg.append(
                f'<line x1="{x0}" y1="{ty:.1f}" x2="{x0+pw}" y2="{ty:.1f}" stroke="#e2e8f0" stroke-width="1"/>'
            )
            svg.append(
                f'<text x="{x0-8}" y="{ty+4:.1f}" text-anchor="end" font-family="DejaVu Sans, Arial, sans-serif" font-size="11" fill="#475569">{val:.2f}</text>'
            )
        slot_w = pw / max(1, len(labels))
        bar_w = slot_w * 0.52
        for idx, (lbl, val) in enumerate(zip(labels, values)):
            bh = (val / max_v) * ph
            bx = x0 + idx * slot_w + (slot_w - bar_w) / 2.0
            by = y0 + ph - bh
            svg.append(
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="4" fill="{color}"/>'
            )
            svg.append(
                f'<text x="{bx + bar_w/2:.1f}" y="{by - 6:.1f}" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="11" font-weight="bold" fill="#0f172a">{val:.2f} {unit}</text>'
            )
            svg.append(
                f'<text x="{bx + bar_w/2:.1f}" y="{y0+ph+20}" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="12" fill="#1e293b">{lbl}</text>'
            )

    _panel(70, "Mean Latency (ms, lower is better)", latencies, "ms", "#2563eb")
    _panel(500, "Throughput (req/s, higher is better)", throughputs, "req/s", "#059669")
    svg.append("</svg>")
    out_svg.write_text("\n".join(svg), encoding="utf-8")


def write_svg_line_scaling(
    out_svg: Path,
    title: str,
    rows_fast: List[Dict[str, float | str]],
    rows_io: List[Dict[str, float | str]],
) -> None:
    """Write a crisp dual-panel SVG line chart for worker counts 1, 2, 4, 8, 16."""
    w, h = 920, 420
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{w//2}" y="28" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="17" font-weight="bold" fill="#1e293b">{title}</text>',
        '<rect x="275" y="40" width="14" height="14" fill="#2563eb"/><text x="295" y="52" font-family="DejaVu Sans, Arial, sans-serif" font-size="12" fill="#1e293b">Pure RPC getMark (0 ms delay)</text>',
        '<rect x="520" y="40" width="14" height="14" fill="#d97706"/><text x="540" y="52" font-family="DejaVu Sans, Arial, sans-serif" font-size="12" fill="#1e293b">I/O-bound RPC (6 ms simulated wait)</text>',
    ]

    workers = [int(r["workers"]) for r in rows_fast]

    def _line_panel(x0: int, panel_title: str, key: str, unit: str) -> None:
        pw, ph = 370, 260
        y0 = 90
        vals_a = [float(r[key]) for r in rows_fast]
        vals_b = [float(r[key]) for r in rows_io]
        max_v = max(max(vals_a), max(vals_b)) * 1.18
        svg.append(
            f'<text x="{x0 + pw//2}" y="{y0 - 14}" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="14" font-weight="bold" fill="#334155">{panel_title}</text>'
        )
        svg.append(f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y0+ph}" stroke="#64748b" stroke-width="1.5"/>')
        svg.append(f'<line x1="{x0}" y1="{y0+ph}" x2="{x0+pw}" y2="{y0+ph}" stroke="#64748b" stroke-width="1.5"/>')

        for tick in range(5):
            val = max_v * tick / 4.0
            ty = y0 + ph - (ph * tick / 4.0)
            svg.append(f'<line x1="{x0}" y1="{ty:.1f}" x2="{x0+pw}" y2="{ty:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
            svg.append(f'<text x="{x0-8}" y="{ty+4:.1f}" text-anchor="end" font-family="DejaVu Sans, Arial, sans-serif" font-size="11" fill="#475569">{val:.1f}</text>')

        xs = [x0 + 25 + i * ((pw - 50) / (len(workers) - 1)) for i in range(len(workers))]
        for x, wk in zip(xs, workers):
            svg.append(f'<text x="{x:.1f}" y="{y0+ph+20}" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="12" fill="#1e293b">{wk}w</text>')
        svg.append(f'<text x="{x0 + pw//2}" y="{y0+ph+42}" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="12" fill="#475569">Server Worker Threads</text>')

        for vals, color, dy_lbl in ((vals_a, "#2563eb", -10), (vals_b, "#d97706", 16)):
            pts = [(x, y0 + ph - (v / max_v) * ph) for x, v in zip(xs, vals)]
            poly = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.5" points="{poly}"/>')
            for (px, py), v in zip(pts, vals):
                svg.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="{color}"/>')
                svg.append(
                    f'<text x="{px:.1f}" y="{py + dy_lbl:.1f}" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="10" font-weight="bold" fill="{color}">{v:.1f}</text>'
                )

    _line_panel(70, "Mean Latency vs Worker Threads (ms)", "mean_latency_ms", "ms")
    _line_panel(510, "Throughput vs Worker Threads (req/s)", "throughput_rps", "req/s")
    svg.append("</svg>")
    out_svg.write_text("\n".join(svg), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Section 7.4 performance benchmarks.")
    parser.add_argument("--out-dir", default="evidence", help="Output directory for CSV/plots")
    parser.add_argument("--iterations", type=int, default=400, help="Iterations per local/remote run")
    parser.add_argument("--requests-per-run", type=int, default=320, help="Concurrent requests per worker config")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    ns_host = "127.0.0.1"
    ns_port = find_free_port()
    ns_proc = start_nameserver_process(ns_host, ns_port)
    all_rows: List[Dict[str, float | str]] = []
    try:
        # 1) Local vs remote sequential
        tmp = tempfile.TemporaryDirectory()
        srv_proc = start_server_process(
            ns_host=ns_host,
            ns_port=ns_port,
            service_name="GradeServiceBenchLocalRemote",
            workers=8,
            failure_log=os.path.join(tmp.name, "bench_lr.log"),
        )
        try:
            lr_rows = measure_local_vs_remote(
                ns_host, ns_port, "GradeServiceBenchLocalRemote", iterations=args.iterations
            )
            all_rows.extend(lr_rows)
        finally:
            stop_process(srv_proc)
            tmp.cleanup()

        # 2) Worker scaling (pure RPC)
        fast_rows = measure_worker_scaling(
            ns_host,
            ns_port,
            worker_counts=(1, 2, 4, 8, 16),
            client_concurrency=16,
            requests_per_run=args.requests_per_run,
            io_delay_seconds=0.0,
            scenario_prefix="remote_rpc_16clients",
        )
        all_rows.extend(fast_rows)

        # 3) Worker scaling (6 ms simulated disk/IO wait per call, matching Section 4.3)
        io_rows = measure_worker_scaling(
            ns_host,
            ns_port,
            worker_counts=(1, 2, 4, 8, 16),
            client_concurrency=16,
            requests_per_run=160,
            io_delay_seconds=0.006,
            scenario_prefix="remote_io_6ms_16clients",
        )
        all_rows.extend(io_rows)
    finally:
        stop_process(ns_proc)

    csv_path = out_dir / "performance_results.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "scenario",
                "workers",
                "requests",
                "mean_latency_ms",
                "p95_latency_ms",
                "throughput_rps",
            ],
        )
        writer.writeheader()
        for row in all_rows:
            writer.writerow(
                {
                    "scenario": row["scenario"],
                    "workers": row["workers"],
                    "requests": row["requests"],
                    "mean_latency_ms": f"{float(row['mean_latency_ms']):.4f}",
                    "p95_latency_ms": f"{float(row['p95_latency_ms']):.4f}",
                    "throughput_rps": f"{float(row['throughput_rps']):.2f}",
                }
            )

    summary_lines = [
        "KYUCampusGrade Performance Benchmark Summary (Section 7.4)",
        "=" * 78,
        f"{'Scenario':<28} {'Workers':>7} {'Reqs':>6} {'Mean(ms)':>10} {'P95(ms)':>10} {'Throughput(req/s)':>18}",
        "-" * 78,
    ]
    for row in all_rows:
        summary_lines.append(
            f"{str(row['scenario']):<28} {int(row['workers']):>7} {int(row['requests']):>6} "
            f"{float(row['mean_latency_ms']):>10.4f} {float(row['p95_latency_ms']):>10.4f} "
            f"{float(row['throughput_rps']):>18.2f}"
        )
    summary_text = "\n".join(summary_lines) + "\n"
    (out_dir / "performance_summary.txt").write_text(summary_text, encoding="utf-8")
    print(summary_text, flush=True)

    write_svg_bar_comparison(
        out_dir / "latency_throughput_comparison.svg",
        "Local Direct Call vs Remote Pyro5 Call (Sequential getMark)",
        ["Local Call", "Remote Pyro5 Call"],
        [float(lr_rows[0]["mean_latency_ms"]), float(lr_rows[1]["mean_latency_ms"])],
        [float(lr_rows[0]["throughput_rps"]), float(lr_rows[1]["throughput_rps"])],
    )
    write_svg_line_scaling(
        out_dir / "worker_threads_scaling.svg",
        "Worker Thread Scaling (1, 2, 4, 8, 16 Workers | 16 Concurrent Clients)",
        fast_rows,
        io_rows,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
