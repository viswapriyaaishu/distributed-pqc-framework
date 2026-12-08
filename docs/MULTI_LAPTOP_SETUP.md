# Multi-Laptop Setup and Physical Test Procedure

**Evaluation status:** Physical deployment evaluation was completed on two Windows 11 laptops. Laptop A hosted the coordinator and three workers; Laptop B hosted one additional worker. This guide distinguishes the completed evaluation from optional replication and future larger-scale tests.

## Completed physical evaluation topology

```text
Laptop A
  Coordinator :8000
  Worker A9001 :9001
  Worker A9002 :9002
  Worker A9003 :9003
  Dashboard (optional) :8501

Laptop B
  Worker B9001 :9001
```

The completed evaluation used four worker processes across two physical Windows 11 laptops. Workers on the same laptop used distinct listening ports. This does not establish larger-scale or geographically distributed cluster support.

## Step-by-step
1. Follow `DEPLOYMENT_WINDOWS.md` sections 1-8 for deployment, networking and worker verification.
2. On every laptop: `.\scripts\check_network.ps1 -CoordinatorUrl "http://<COORDINATOR-IP>:8000"` -> TCP test succeeds, `/health` returns ok.
3. On A: `GET /api/v1/workers/check` (or the dashboard *Workers* page) shows every worker `reachable: true`.
4. Optional additional calibration (not required for the recorded final physical evaluation): on each laptop run `.\.venv\Scripts\python.exe -m dpqc.benchmark.crypto_microbench` and keep the CSVs (`results\phase2_microbench`).
5. Optional per-laptop baseline comparison for extended experiments (not part of the recorded final physical evaluation): copy `results\workloads\*.jsonl.gz` from A to each laptop, then run `.\.venv\Scripts\python.exe -m dpqc.benchmark.local_baseline --algorithm ML-DSA-65 --n 5000 --invalid-pct 5 --seed 12345 --workload-dir ".\results\workloads"` so each laptop uses the copied workload directory.
6. For a new experiment, run `run_experiment.ps1` from Laptop A as described in Section 9 of `DEPLOYMENT_WINDOWS.md`. Choose the workload size and repeat count explicitly. The example command in that guide is illustrative, not a reproduction of the recorded evaluation. The recorded main physical benchmark used N = 1000 and three repeats; each of the two physical fault-injection experiments submitted 5,000 jobs.
7. **Fault test on real hardware:** start `run_experiment.ps1 ... -Fault` with workers started using `-EnableFaultInjection` (injects a `partition`), *or* while an experiment runs physically close the worker window / disconnect its Wi-Fi / pull its cable. Observe the dashboard *Fault tolerance* page: reassigned vs recovered vs permanently failed jobs. Reconnect or restart the worker (`start_worker.ps1` again): it re-registers and is used again.
8. Optional automated physical acceptance test (separate from the completed physical benchmark and fault-injection evidence):
```powershell
$env:DPQC_PHYSICAL_COORDINATOR = "http://<COORDINATOR-IP>:8000"
$env:DPQC_AUTH_TOKEN = "<same token configured on the coordinator>"
$env:DPQC_PHYSICAL_MIN_MACHINES = "2"
.\.venv\Scripts\python.exe -m pytest tests\physical -m physical -v
```
It checks for at least two distinct worker hostnames different from the coordinator, a `multi_host` deployment classification, zero verdict mismatches and zero failed jobs. The recorded pytest run skipped this test because `DPQC_PHYSICAL_COORDINATOR` was not set; the completed physical experiments were validated separately.
9. Archive `results\dpqc.sqlite3`, `results\suites\`, exports and screenshots; record hardware, OS build, network type, and AP/switch model in your report.

## Record sheet (fill in per laptop)
Model, CPU, RAM, OS build, Python version, power mode, network (Wi-Fi band/RSSI or Ethernet speed), worker id, `--verify-processes`.


