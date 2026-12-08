# Windows 11 Deployment Guide

This guide describes deployment on Windows 11 using the project's PowerShell scripts.

## 1. Deployment topology

The completed physical evaluation used two Windows 11 laptops and four worker processes.

| Machine | Role | Port |
|---|---|---:|
| Laptop A | Coordinator | 8000 |
| Laptop A | Worker A9001 | 9001 |
| Laptop A | Worker A9002 | 9002 |
| Laptop A | Worker A9003 | 9003 |
| Laptop B | Worker B9001 | 9001 |
| Laptop A | Dashboard (optional) | 8501 |

Multiple workers can run on one laptop when each worker uses a distinct listening port. Different laptops may reuse a port because they have different IP addresses.

The coordinator generates and signs synthetic transactions. Workers receive verification jobs and return their results. Private signing keys remain at the coordinator.

This topology describes the completed physical evaluation; it does not imply that larger clusters or geographically distributed deployments have been validated.

## 2. Prerequisites

Install the following on every laptop:

- Windows 11, 64-bit.
- Python 3.10 or later, compatible with the project dependencies.
- Git, if cloning the repository instead of extracting its ZIP archive.
- PowerShell.
- Network connectivity between the coordinator and worker laptops.

Use the same project version and dependency configuration on every machine.

Check Python:

```powershell
py -3 --version
```

Allow project scripts for the current PowerShell session:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

For physical testing, connect all laptops to the same trusted LAN. Set the Windows network profile to Private when appropriate.

## 3. Install the project

Extract or clone the repository on every laptop, then enter its root directory.

For a ZIP archive:

```powershell
Expand-Archive -Path "$HOME\Downloads\distributed-pqc-framework.zip" -DestinationPath "$HOME\" -Force
Set-Location "$HOME\distributed-pqc-framework"
```

Run the setup script on Laptop A:

```powershell
.\scripts\setup_windows.ps1
```

The script creates the virtual environment, installs dependencies, installs the project in editable mode, and creates `.env` if it does not already exist.

The coordinator setup generates a shared authentication token. Provide that same token securely to the worker laptops.

On each worker laptop, run:

```powershell
.\scripts\setup_windows.ps1 -Token "<same coordinator token>"
```

**Important:** The setup script leaves an existing `.env` unchanged. If a laptop already has an `.env` file with a different token, update its `DPQC_AUTH_TOKEN` entry manually before starting the service. Do not commit `.env` or share it publicly.

The setup script also checks the project's cryptographic imports and displays detected IPv4 addresses.

## 4. Identify LAN addresses

On each laptop:

```powershell
Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object {
        $_.IPAddress -notlike "127.*" -and
        $_.IPAddress -notlike "169.254.*"
    } |
    Select-Object InterfaceAlias, IPAddress

ipconfig
```

Identify the active Wi-Fi or Ethernet adapter.

Record Laptop A's LAN IPv4 address. The examples below use:

`<COORDINATOR-IP>`

Replace this example with the actual coordinator address.

Do not use `127.0.0.1` for communication between different laptops.

## 5. Configure Windows Firewall

Open PowerShell as Administrator.

On Laptop A, allow the coordinator and its three worker ports:

```powershell
.\scripts\open_firewall.ps1 -Role coordinator
.\scripts\open_firewall.ps1 -Role worker -Port 9001
.\scripts\open_firewall.ps1 -Role worker -Port 9002
.\scripts\open_firewall.ps1 -Role worker -Port 9003
```

On Laptop B:

```powershell
.\scripts\open_firewall.ps1 -Role worker -Port 9001
```

The script restricts inbound access to `LocalSubnet` and the Private/Domain firewall profiles.

If the dashboard must be accessed remotely, configure its firewall rule too:

```powershell
.\scripts\open_firewall.ps1 -Role dashboard
```

Do not expose these services to the public internet.

## 6. Start the coordinator

On Laptop A, open a PowerShell terminal in the repository directory:

```powershell
.\scripts\start_coordinator.ps1
```

The default configuration is:

- Host binding: `0.0.0.0`
- Port: `8000`
- Scheduling policy: `least_outstanding`

Keep this terminal running.

The coordinator prints its detected LAN addresses.

## 7. Start workers

The completed physical topology runs three worker processes on Laptop A and one worker process on Laptop B.

On Laptop A, open three separate PowerShell terminals in the repository directory. Start one worker in each terminal:

```powershell
.\scripts\start_worker.ps1 -CoordinatorUrl "http://<COORDINATOR-IP>:8000" -Port 9001 -WorkerId A9001
.\scripts\start_worker.ps1 -CoordinatorUrl "http://<COORDINATOR-IP>:8000" -Port 9002 -WorkerId A9002
.\scripts\start_worker.ps1 -CoordinatorUrl "http://<COORDINATOR-IP>:8000" -Port 9003 -WorkerId A9003
```

Run each command in its own terminal.

On Laptop B, start its worker:

```powershell
.\scripts\start_worker.ps1 -CoordinatorUrl "http://<COORDINATOR-IP>:8000" -Port 9001 -WorkerId B9001
```

Replace `<COORDINATOR-IP>` with Laptop A's actual LAN IPv4 address. Keep all worker terminals open while experiments run.

Each worker must have a unique worker ID. Workers on the same laptop must use different ports.

The worker script attempts to identify its LAN address automatically. If the wrong network adapter is selected, specify that worker laptop's own LAN address using `-AdvertiseHost`:

```powershell
.\scripts\start_worker.ps1 -CoordinatorUrl "http://<COORDINATOR-IP>:8000" -Port 9001 -WorkerId B9001 -AdvertiseHost "<WORKER-LAN-IP>"
```

`<WORKER-LAN-IP>` means the LAN address of the machine running that worker, not the coordinator address. Use the appropriate port and worker ID for each process.

## 8. Verify connectivity

From a worker laptop:

```powershell
.\scripts\check_network.ps1 `
    -CoordinatorUrl "http://<COORDINATOR-IP>:8000"
```

Check that:

- The TCP connection succeeds.
- `GET /health` responds successfully.
- The authenticated worker-list request succeeds.

On the coordinator laptop, inspect:

```text
http://localhost:8000/docs
```

Use the `X-DPQC-Token` header for authenticated API operations.

Check `GET /api/v1/workers` and confirm that the expected workers are ACTIVE and reachable.

Also check:

```text
GET /api/v1/workers/check
```

A worker that registers but is not reachable requires investigation of its advertised address, firewall, and network connectivity.

## 9. Run experiments

Run benchmark suites from Laptop A, where the coordinator is running.

The following is an illustrative fresh benchmark command. It uses the default six-algorithm configuration, 1,000 transactions, three repeats and a batch size of 10.

```powershell
.\scripts\run_experiment.ps1 `
    -CoordinatorUrl "http://<COORDINATOR-IP>:8000" `
    -N 1000 `
    -Repeats 3 `
    -BatchSize 10 `
    -SuiteId "example_physical_benchmark"
```

Replace the coordinator placeholder with Laptop A's LAN IPv4 address. Use a unique suite ID for each new run.

The default algorithms are Ed25519, ML-DSA-44, ML-DSA-65, ML-DSA-87, Falcon-512 and Falcon-1024.

The `-WorkerCounts` and `-Policies` parameters can request additional worker-count and scheduling-policy experiments. The `-Fault` switch enables the runner's fault-injection mode; use it only for a controlled fault-injection experiment.

This example does not reproduce the recorded final physical benchmark, scheduling evaluation or fault-injection runs. Refer to `TESTING.md` and `EXPERIMENTAL_METHODOLOGY.md` for the recorded suite details and results.

Confirm the workers are healthy before starting a suite.

## 10. Dashboard and result export

Start the dashboard on the machine hosting the project:

```powershell
.\scripts\start_dashboard.ps1
```

The dashboard is normally available at:

```text
http://localhost:8501
```

Provide the coordinator URL and authentication token in the dashboard sidebar.

Export stored results:

```powershell
.\.venv\Scripts\python.exe -m dpqc.storage.export `
    --db results\dpqc.sqlite3 `
    --out results\exports
```

Generate a Markdown report:

```powershell
.\.venv\Scripts\python.exe -m dpqc.benchmark.report `
    --results results `
    --out results\REPORT.md
```

## 11. Shutdown

Press `Ctrl+C` in each coordinator, worker, and dashboard terminal.

Alternatively, run this on each laptop:

```powershell
.\scripts\stop_services.ps1
```

Remove firewall rules when no longer needed. For example:

```powershell
.\scripts\open_firewall.ps1 -Role coordinator -Remove
.\scripts\open_firewall.ps1 -Role worker -Port 9001 -Remove
```

## 12. Security considerations

- Authentication uses the shared `DPQC_AUTH_TOKEN`.
- Service communication currently uses HTTP, not HTTPS.
- TLS and mutual TLS are not implemented.
- Never expose coordinator or worker ports directly to the public internet.
- Use a trusted private network for physical experiments.
- Do not commit `.env`, private keys, or authentication tokens.
- Fault injection should only be enabled during controlled experiments.
- Workers perform verification and do not receive coordinator signing private keys.

## 13. Testing status

The project has been tested on Windows 11 using both localhost multi-process execution and a physical two-laptop deployment.

### Historical localhost evaluation

The historical localhost benchmark suites covered:

- Six signature algorithms.
- Transaction workloads of 1,000 and 5,000.
- Three repeats.
- Worker configurations of 1, 2 and 3.

These are localhost multi-process measurements. They do not establish physical multi-machine performance.

### Final physical two-laptop evaluation

The completed physical deployment used:

- Laptop A: coordinator and three worker processes.
- Laptop B: one additional worker process.
- Four workers across two Windows 11 laptops.

The physical benchmark evaluation included 36 main benchmark runs across six algorithms, baseline and distributed configurations, and three repeats.

The scheduling evaluation recorded 90 runs, including 54 explicit scheduling-policy comparison runs.

Two physical fault-injection experiments each submitted 5,000 jobs: one worker network-partition experiment and one worker-crash experiment. Both completed with zero verdict mismatches and zero permanently failed jobs.

See `TESTING.md`, `RESULTS_AND_ANALYSIS.md` and `EXPERIMENTAL_METHODOLOGY.md` for detailed validation records, methodology and limitations.

These results validate the tested two-laptop configuration only. They do not establish production Solana validator performance, large-scale cluster scalability, Byzantine fault tolerance or exactly-once execution.
