# Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Python 3.10+ not found` | Python missing / not on PATH | Reinstall from python.org with *Add to PATH*; reopen PowerShell |
| Script blocked: *running scripts is disabled* | Execution policy | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |
| `pip install pqcrypto` fails | 32-bit Python or unsupported Python | Use 64-bit Python 3.10-3.12; `pqcrypto==1.0.0` ships a Windows x86-64 `abi3` wheel |
| Worker warns *coordinator could NOT reach this worker* | Worker firewall, wrong advertised IP, Public network profile | `open_firewall.ps1 -Role worker`; set the network to Private; pass `-AdvertiseHost "<WORKER-LAN-IP>"`; check `check_network.ps1` |
| Worker loops with *registration failed* / connection refused | Coordinator not running, wrong IP/port, coordinator firewall | Start coordinator; `Test-NetConnection "<COORDINATOR-IP>" -Port 8000`; `open_firewall.ps1 -Role coordinator` |
| *coordinator rejected the auth token (HTTP 401)* | Different `DPQC_AUTH_TOKEN` on laptops | Re-run `setup_windows.ps1 -Token "<SHARED-TOKEN>"` (or edit `.env`); restart the service |
| Worker registered with a `172.x` / `<VIRTUAL-NETWORK-IP>` address | Auto-detected a virtual adapter (VirtualBox/WSL/Hyper-V) | Pass `-AdvertiseHost "<WORKER-LAN-IP>"` |
| Experiment returns HTTP 409 | Fewer ACTIVE workers than requested | Dashboard *Workers* page / `GET /api/v1/workers`; wait for re-registration |
| Worker shows UNAVAILABLE after a run | It was fault-injected, rebooted, or lost Wi-Fi | `heartbeat_timeout`/`not_reachable` recover by themselves when heartbeats resume; `dispatch_failures` recovers after `probe_cooldown_s` once healthy; or restart the worker |
| Speedup < 1 | Per-job verification is cheaper than HTTP cost, or workers share one CPU | Increase batch size, compare larger workloads, check worker utilisation, and test workers on separate physical machines. Compare crypto latency with end-to-end service latency before attributing the slowdown to an algorithm. |
| `Address already in use` | Port taken | Start another worker using a distinct port, for example `.\scripts\start_worker.ps1 -CoordinatorUrl http://<coordinator-IP>:8000 -Port 9002`. Allow that same port through the firewall with `.\scripts\open_firewall.ps1 -Role worker -Port 9002` from Administrator PowerShell. Use `stop_services.ps1` only when you intend to stop existing services |
| Experiment hangs at *GENERATING_WORKLOAD* | Generating large synthetic workloads can be CPU-intensive because transactions must be signed; the latest recorded local ML-DSA-87 signing measurement was approximately 37.9 ms per signature (machine- and run-dependent) | Allow generation to finish; generated workloads are cached under `results\workloads` |
| Dashboard empty | Wrong URL/token, no completed experiments | Sidebar; run `run_experiment.ps1` |
| Windows Defender prompts on first start | Python opens a listening socket | Allow on **Private** networks only |
| Wi-Fi client isolation | AP blocks laptop-to-laptop traffic | Disable AP/client isolation, use a phone hotspot that permits it, or Ethernet |


## Physical evaluation notes

The completed two-laptop evaluation used four worker processes across
two Windows 11 laptops. Physical fault-injection tests covered a worker
network partition and a worker crash, with 5,000 submitted jobs per test.
Both tests completed with zero verdict mismatches and zero permanently
failed jobs.

If a worker becomes unavailable during a fault test, allow the configured
heartbeat detection and retry/reassignment process to operate. Check the
coordinator's worker status and experiment results before restarting
services. Restarting services prematurely can interrupt an active test.

## Interpreting distributed performance

A distributed run can be slower than the local baseline when HTTP,
serialization, coordination and network overhead exceed the time saved
by parallel verification. This is an observed performance outcome, not
automatically a deployment failure. Compare crypto latency, end-to-end
service latency, batch size and worker utilisation before diagnosing it.

The physical results represent the tested two-laptop configuration;
they do not establish performance at larger cluster sizes.
