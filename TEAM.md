# Team Charter — KYUCampusGrade

**Course:** SPC 2401: Distributed Operating Systems  
**Group Name:** Adeptus_mechanicus (Group 10)  
**GitHub Repository:** `SPC240_Adeptus_mechanicus`  
**Lecturer Collaborator:** `ewairi`  
**Release Tag:** `v1.0`

---

## Group Members & Assigned Roles

> **Assignment Rule:** Maximum 5 members. Every member takes one combined role: **(1) write code**, **(2) author part of the analysis**, and **(3) review someone else's pull request**.

| # | Full Name | Registration Number | GitHub Username | Code & Repository Deliverable Owned | Analysis Section Authored | PR / Work Reviewed & Merged |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Robert Thuo (Team Lead) | `CT101/G/18144/23` | `@murabacha` | Core `src/kyucampusgrade/` implementation (models, interfaces, thread-safe store, Pyro5 service & registry, lease-based notifier, fault handling, CLI clients, demo) | Section 1 & Section 2: Remote Invocation (RMI), Notification & Middleware | Co-merged own `src/` PRs (`#2`, `#4`); reviewed Lewis Gachanja (`#16`); approved & merged David Kuria (`#18`, `test/concurrency-and-faults`) |
| 2 | David Mathenge | `CT101/G/17942/23` | `@davemOps` | Automated unit tests & test evidence (`tests/__init__.py`, `conftest_helpers.py`, `test_unit_store_and_service.py`, `evidence/unit_integration_test_output.txt`, `evidence/unit_test_terminal_evidence.png`) | Section 3: OS Types, Processes & Threads | Reviewed & merged Robert Thuo's `src/` PRs (`#6`, `#8`) |
| 3 | Waithaka Simon | `CT101/G/18874/23` | `@Waithaka-Simon` | Local vs. remote latency benchmarks & thread-scaling plots (`tests/benchmark_performance.py`, `evidence/performance_results.csv`, `performance_summary.txt`, `latency_throughput_comparison.png`, `worker_threads_scaling.png`) | Section 4: Threads, Synchronisation & Invocation Cost | Reviewed & merged Robert Thuo's `src/` PR (`#10`) and Lewis Gachanja (`#16`, `docs/report-and-diagrams`) |
| 4 | David Kuria | `CT101/G/18149/23` | `@Leader-thee` | 20-client concurrency stress tests & failure logs (`tests/test_concurrency_and_failures.py`, `evidence/concurrency_failure_test_output.txt`, `evidence/failures.log`) | Section 5: Amoeba Case Study | Reviewed integration & evaluation deliverables (`#16`, `docs/report-and-diagrams`) |
| 5 | Lewis Gachanja | `CT101/G/20211/23` | `@Lewis-MG` | Multiprocess integration test (`tests/test_integration_multiprocess.py`, `evidence/integration_demo.log`), architecture & UML class diagrams (`docs/*.png`), technical report (`docs/report.pdf`, `docs/contributions.html`), GitHub contribution audit (`evidence/terminal_evidence.png`), `TEAM.md` & `README.md` | Section 7: Testing & Evaluation | Reviewed & merged Waithaka Simon (`#14`, `perf/benchmarks-and-graphs`) |

---

## Collaboration Ground Rules

1. **No direct pushes to `main`.** All changes enter `main` via feature branches and reviewed pull requests.
2. **Every member commits meaningfully** (small, descriptive commits; no compiled `.pyc` files or secrets).
3. **Every member reviews and approves at least one peer's Pull Request** before merge.
4. **Final submission:** Tag the completed `main` branch as `v1.0` and export the ZIP archive.
