# KYUCampusGrade — Distributed Grading Service (Python Pyro5)

**Course:** SPC 2401: Distributed Operating Systems (Kirinyaga University)  
**Scenario:** KYUCampusGrade (`GradeService` + `StudentListener` callbacks)  
**Middleware:** Python 3 + Pyro5 (Python Remote Objects)

---

## 1. Repository Layout

```text
.
├── src/kyucampusgrade/
│   ├── __init__.py
│   ├── config.py            # Env/CLI configuration (zero hard-coded host/port)
│   ├── models.py            # Serpent-serializable dataclasses & remote exceptions
│   ├── interfaces.py        # GradeService & StudentListener ABC contracts
│   ├── store.py             # Thread-safe MarksStore + request-ID deduplication
│   ├── notifier.py          # Leased NotificationManager + separate callback pool
│   ├── faults.py            # Timeout/retry helper + UTC failure logger
│   ├── service.py           # @Pyro5.api.expose GradeServiceImpl + worker pool
│   ├── registry.py          # Pyro5 Name Server runner
│   ├── server.py            # Pyro5 Daemon server runner
│   ├── lecturer_client.py   # Lecturer CLI & client wrapper
│   ├── student_client.py    # Student CLI & callback daemon wrapper
│   └── demo.py              # Automated end-to-end demo script
├── tests/
│   ├── conftest_helpers.py
│   ├── test_unit_store_and_service.py
│   ├── test_integration_multiprocess.py
│   ├── test_concurrency_and_failures.py
│   └── benchmark_performance.py
├── docs/
│   ├── report.md            # Complete Sections 1–5, 7 & 8.3 report
│   ├── report.pdf           # Compiled PDF report with diagrams & plots
│   ├── class_diagram.svg / .png
│   ├── architecture_diagram.svg / .png
│   └── CONTRIBUTION_STATEMENT_TEMPLATE.md
├── evidence/                # Captured test logs, failure logs, CSV & plots
├── TEAM.md                  # Group name, members, reg numbers, and roles
├── CONTRIBUTING.md          # Branching, PR, review, and tagging guide
├── requirements.txt
└── README.md
```

---

## 2. Setup & Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Verify Pyro5 installation:

```bash
python -c "import Pyro5; print(Pyro5.__version__)"
```

---

## 3. Configuration (No Hard-Coded Host or Port)

All endpoints and runtime parameters are configurable via CLI flags or environment variables:

| Environment Variable | CLI Flag | Default | Description |
| :--- | :--- | :--- | :--- |
| `KYU_NS_HOST` | `--ns-host` | `127.0.0.1` | Pyro5 Name Server host |
| `KYU_NS_PORT` | `--ns-port` | `9090` | Pyro5 Name Server port |
| `KYU_SERVER_HOST` | `--host` | `127.0.0.1` | Server bind host |
| `KYU_SERVER_PORT` | `--port` | `0` (ephemeral) | Server bind port |
| `KYU_SERVICE_NAME` | `--service-name` | `GradeService` | Logical name in Name Server |
| `KYU_SERVER_WORKERS` | `--workers` | `16` | Server worker thread pool size |
| `KYU_NOTIFY_WORKERS` | `--notify-workers` | `20` | Notification callback pool size |
| `KYU_LEASE_SECONDS` | `--lease-seconds` | `300.0` | Subscription lease duration (s) |
| `KYU_TIMEOUT_SECONDS` | `--timeout` | `2.5` | Client RPC timeout (s) |
| `KYU_MAX_RETRIES` | `--retries` | `3` | Client retry attempts on comm error |
| `KYU_FAILURE_LOG` | `--failure-log` | `evidence/failures.log` | Timestamped failure log path |

---

## 4. Build & Run Steps (4 Terminals)

Set `PYTHONPATH=src` in each terminal (from the repository root):

### Terminal 1 — Start the Registry (Pyro5 Name Server)
```bash
PYTHONPATH=src python -m kyucampusgrade.registry --ns-host 127.0.0.1 --ns-port 9090
```

### Terminal 2 — Start the GradeService Server
```bash
PYTHONPATH=src python -m kyucampusgrade.server \
  --ns-host 127.0.0.1 --ns-port 9090 \
  --host 127.0.0.1 --port 0 \
  --service-name GradeService \
  --workers 16 --notify-workers 20 --lease-seconds 300
```

### Terminal 3 — Start a Student Client (Subscribes with Lease & Waits for Callback)
```bash
PYTHONPATH=src python -m kyucampusgrade.student_client \
  --ns-host 127.0.0.1 --ns-port 9090 \
  --student-id KYU001 --unit SPC2401 --lease-seconds 300 \
  listen --wait-seconds 60
```

To fetch a mark directly:
```bash
PYTHONPATH=src python -m kyucampusgrade.student_client \
  --ns-host 127.0.0.1 --ns-port 9090 \
  --student-id KYU001 get SPC2401
```

### Terminal 4 — Run the Lecturer Client
Submit individual marks and publish:
```bash
PYTHONPATH=src python -m kyucampusgrade.lecturer_client \
  --ns-host 127.0.0.1 --ns-port 9090 \
  submit KYU001 SPC2401 78

PYTHONPATH=src python -m kyucampusgrade.lecturer_client \
  --ns-host 127.0.0.1 --ns-port 9090 \
  publish SPC2401
```

Or run the lecturer demo sequence:
```bash
PYTHONPATH=src python -m kyucampusgrade.lecturer_client \
  --ns-host 127.0.0.1 --ns-port 9090 demo --unit SPC2401
```

### Single-Command End-to-End Demo
```bash
PYTHONPATH=src python -m kyucampusgrade.demo
```

---

## 5. Running Tests & Benchmarks

Run all unit, multi-process integration, concurrency, and failure tests:
```bash
python -m unittest discover -s tests -v
```

Run the Section 7.4 performance benchmark (generates `evidence/performance_results.csv` and SVG plots):
```bash
python tests/benchmark_performance.py --out-dir evidence
```
