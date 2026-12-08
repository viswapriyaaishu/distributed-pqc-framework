import csv
import statistics
from pathlib import Path

import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
EXPORTS = ROOT / "results" / "final_evidence" / "exports"
OUT = ROOT / "results" / "final_evidence" / "figures"
OUT.mkdir(parents=True, exist_ok=True)

BENCHMARK_SUITE = "suite-20261209-164015"
POLICY_SUITE = "suite-20261209-165245"

ALGORITHMS = [
    "Ed25519", "ML-DSA-44", "ML-DSA-65",
    "ML-DSA-87", "Falcon-512", "Falcon-1024"
]
POLICIES = ["least_outstanding", "random", "round_robin"]

FAULTS = {
    "Partition": {
        "baseline": "exp-20261209-113622-3c8b32",
        "normal": "exp-20261209-113624-8b083f",
        "fault": "exp-20261209-113627-4efbfa",
    },
    "Crash": {
        "baseline": "exp-20261209-114510-019639",
        "normal": "exp-20261209-114512-231196",
        "fault": "exp-20261209-114516-0f5d2f",
    },
}

def load_csv(filename):
    path = EXPORTS / filename
    if not path.exists():
        raise FileNotFoundError(f"Missing evidence export: {path}")
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

def number(row, field):
    value = row.get(field, "")
    if value is None or str(value).strip() == "":
        raise ValueError(f"Missing numeric field {field} in {row.get('experiment_id')}")
    return float(value)

def mean_sd(values):
    if len(values) != 3:
        raise ValueError(f"Expected 3 repeats, found {len(values)}")
    return statistics.mean(values), statistics.stdev(values)

experiments = load_csv("all_experiment_summary.csv")
workers = load_csv("all_worker_performance.csv")

def selected_suite(suite_id):
    return [
        r for r in experiments
        if r.get("suite_id") == suite_id
        and r.get("status") == "COMPLETED"
    ]

benchmark = selected_suite(BENCHMARK_SUITE)
policy_rows = selected_suite(POLICY_SUITE)

# Validate the benchmark suite: 6 algorithms x 3 repeats x 2 run types.
if len(benchmark) != 36:
    raise ValueError(f"Expected 36 benchmark runs, found {len(benchmark)}")

benchmark_stats = {}
for algorithm in ALGORITHMS:
    baseline = [
        number(r, "summary.throughput_tps")
        for r in benchmark
        if r.get("summary.algorithm") == algorithm
        and r.get("name") == "A-baseline"
    ]
    distributed = [
        number(r, "summary.throughput_tps")
        for r in benchmark
        if r.get("summary.algorithm") == algorithm
        and r.get("name") == "C-workers-4"
    ]
    benchmark_stats[algorithm] = {
        "baseline": mean_sd(baseline),
        "distributed": mean_sd(distributed),
    }

# Validate explicit policy runs only. C-workers-4 is deliberately excluded.
explicit_policy_rows = [
    r for r in policy_rows
    if str(r.get("name", "")).startswith("G-policy-")
]
if len(explicit_policy_rows) != 54:
    raise ValueError(
        f"Expected 54 explicit policy runs (6 algorithms x 3 policies x 3 repeats), "
        f"found {len(explicit_policy_rows)}"
    )

policy_stats = {}
for algorithm in ALGORITHMS:
    policy_stats[algorithm] = {}
    for policy in POLICIES:
        values = [
            number(r, "summary.throughput_tps")
            for r in explicit_policy_rows
            if r.get("summary.algorithm") == algorithm
            and r.get("summary.scheduling_policy") == policy
        ]
        policy_stats[algorithm][policy] = mean_sd(values)

# Validate all fault experiment IDs and worker records.
fault_rows = {}
for scenario, ids in FAULTS.items():
    fault_rows[scenario] = {}
    for kind, experiment_id in ids.items():
        matches = [
            r for r in experiments
            if r.get("experiment_id") == experiment_id
            and r.get("status") == "COMPLETED"
        ]
        if len(matches) != 1:
            raise ValueError(f"Expected one completed record for {experiment_id}")
        fault_rows[scenario][kind] = matches[0]

# Validate correctness and recovery invariants for both fault-injection runs.
EXPECTED_WORKERS = [
    "worker-01",
    "worker-02",
    "worker-03",
    "worker-04",
]

for scenario in FAULTS:
    row = fault_rows[scenario]["fault"]

    expected_values = {
        "summary.total_submitted": 5000,
        "summary.verified": 5000,
        "summary.accepted": 4750,
        "summary.rejected": 250,
        "summary.verification_errors": 0,
        "summary.failed_jobs": 0,
        "summary.verdict_mismatches": 0,
        "summary.recovered_jobs": 30,
        "summary.reassigned_jobs": 30,
        "summary.retry_attempts": 30,
        "summary.duplicates_ignored": 0,
        "summary.fault_tolerance.worker_failures_detected": 1,
        "summary.fault_tolerance.failed_batches": 3,
        "summary.fault_tolerance.jobs_requiring_reassignment": 30,
        "summary.fault_tolerance.retry_attempts": 30,
        "summary.fault_tolerance.jobs_recovered": 30,
        "summary.fault_tolerance.jobs_permanently_failed": 0,
        "summary.fault_tolerance.duplicates_ignored": 0,
    }

    for field, expected in expected_values.items():
        actual = int(number(row, field))
        if actual != expected:
            raise ValueError(
                f"{scenario} fault validation failed: "
                f"{field}={actual}, expected={expected}"
            )

    worker_rows = [
        r for r in workers
        if r.get("experiment_id") == FAULTS[scenario]["fault"]
    ]

    worker_ids = [r.get("worker_id") for r in worker_rows]
    if len(worker_rows) != 4 or set(worker_ids) != set(EXPECTED_WORKERS):
        raise ValueError(
            f"{scenario} fault run has unexpected worker records: {worker_ids}"
        )

    completed_total = sum(number(r, "jobs_completed") for r in worker_rows)
    if completed_total != 5000:
        raise ValueError(
            f"{scenario} worker completion total is {completed_total}, expected 5000"
        )

    print(
        f"Validated {scenario} fault run: "
        f"5000 verified, 30 recovered, 0 permanent failures, "
        f"{int(completed_total)} worker completions."
    )

# 1. Baseline vs distributed throughput.
fig, ax = plt.subplots(figsize=(13, 7))
x = list(range(len(ALGORITHMS)))
width = 0.36

baseline_means = [benchmark_stats[a]["baseline"][0] for a in ALGORITHMS]
baseline_sd = [benchmark_stats[a]["baseline"][1] for a in ALGORITHMS]
dist_means = [benchmark_stats[a]["distributed"][0] for a in ALGORITHMS]
dist_sd = [benchmark_stats[a]["distributed"][1] for a in ALGORITHMS]

ax.bar(
    [v - width / 2 for v in x], baseline_means, width,
    yerr=baseline_sd, capsize=4, label="Local baseline"
)
ax.bar(
    [v + width / 2 for v in x], dist_means, width,
    yerr=dist_sd, capsize=4, label="Distributed (4 workers)"
)
ax.set_title("Six-Algorithm Throughput: Local vs Distributed")
ax.set_xlabel("Signature Algorithm")
ax.set_ylabel("Throughput (transactions per second)")
ax.set_xticks(x)
ax.set_xticklabels(ALGORITHMS, rotation=15)
ax.legend()
ax.grid(axis="y", alpha=0.25)
fig.tight_layout()
fig.savefig(OUT / "final_algorithm_throughput.png", dpi=220)
plt.close(fig)

# 2. Explicit scheduling-policy comparison.
fig, ax = plt.subplots(figsize=(14, 7))
width = 0.25

for index, policy in enumerate(POLICIES):
    means = [policy_stats[a][policy][0] for a in ALGORITHMS]
    deviations = [policy_stats[a][policy][1] for a in ALGORITHMS]
    positions = [
        v + (index - 1) * width for v in x
    ]
    ax.bar(
        positions, means, width,
        yerr=deviations, capsize=3, label=policy
    )

ax.set_title("Scheduling Policy Throughput (Three Explicit Repeats)")
ax.set_xlabel("Signature Algorithm")
ax.set_ylabel("Throughput (transactions per second)")
ax.set_xticks(x)
ax.set_xticklabels(ALGORITHMS, rotation=15)
ax.legend(title="Scheduling policy")
ax.grid(axis="y", alpha=0.25)
fig.tight_layout()
fig.savefig(OUT / "final_scheduling_policy_comparison.png", dpi=220)
plt.close(fig)

# 3. Worker contribution during cross-laptop fault experiments.
fault_ids = {
    ids["fault"] for ids in FAULTS.values()
}
fault_workers = [
    r for r in workers
    if r.get("experiment_id") in fault_ids
]

worker_order = [
    "worker-01",
    "worker-02",
    "worker-03",
    "worker-04",
]
worker_labels = [
    "Laptop A - Worker 1",
    "Laptop A - Worker 2",
    "Laptop A - Worker 3",
    "Laptop B - Worker 1",
]

fig, ax = plt.subplots(figsize=(12, 7))
x_fault = [0, 1]
width = 0.18

for index, worker_id in enumerate(worker_order):
    values = []
    for scenario in ["Partition", "Crash"]:
        experiment_id = FAULTS[scenario]["fault"]
        matches = [
            r for r in fault_workers
            if r.get("experiment_id") == experiment_id
            and r.get("worker_id") == worker_id
        ]
        if len(matches) != 1:
            raise ValueError(f"Missing/duplicate worker record: {scenario}, {worker_id}")
        values.append(number(matches[0], "jobs_completed"))

    positions = [v + (index - 1.5) * width for v in x_fault]
    ax.bar(positions, values, width, label=worker_labels[index])

ax.set_title("Successful Jobs Completed by Worker During Fault Tests")
ax.set_xlabel("Fault scenario")
ax.set_ylabel("Successfully completed jobs")
ax.set_xticks(x_fault)
ax.set_xticklabels(["Network partition", "Worker crash"])
ax.legend()
ax.grid(axis="y", alpha=0.25)
fig.tight_layout()
fig.savefig(OUT / "final_fault_worker_contribution.png", dpi=220)
plt.close(fig)

# 4. Recovered and permanently failed jobs.
fig, ax = plt.subplots(figsize=(9, 6))
scenarios = ["Partition", "Crash"]
recovered = [
    number(fault_rows[s]["fault"], "summary.recovered_jobs")
    for s in scenarios
]
permanently_failed = [
    number(fault_rows[s]["fault"], "summary.fault_tolerance.jobs_permanently_failed")
    for s in scenarios
]
positions = list(range(len(scenarios)))
width = 0.34

ax.bar(
    [v - width / 2 for v in positions],
    recovered, width, label="Recovered jobs"
)
ax.bar(
    [v + width / 2 for v in positions],
    permanently_failed, width, label="Permanently failed jobs"
)
ax.set_title("Fault Recovery Outcome (5,000-Job Experiments)")
ax.set_xlabel("Injected fault")
ax.set_ylabel("Number of jobs")
ax.set_xticks(positions)
ax.set_xticklabels(scenarios)
ax.legend()
ax.grid(axis="y", alpha=0.25)
fig.tight_layout()
fig.savefig(OUT / "final_fault_recovery_outcomes.png", dpi=220)
plt.close(fig)

# 5. Throughput under baseline, normal distributed, and faulted distributed runs.
fig, ax = plt.subplots(figsize=(11, 7))
labels = []
values = []
for scenario in ["Partition", "Crash"]:
    for kind, label in [
        ("baseline", "Baseline"),
        ("normal", "Distributed"),
        ("fault", "Fault-injected"),
    ]:
        labels.append(f"{scenario}\n{label}")
        values.append(
            number(fault_rows[scenario][kind], "summary.throughput_tps")
        )

ax.bar(range(len(values)), values)
ax.set_title("Throughput Under Normal and Fault-Injection Conditions")
ax.set_xlabel("Experiment configuration")
ax.set_ylabel("Throughput (transactions per second)")
ax.set_xticks(range(len(labels)))
ax.set_xticklabels(labels)
ax.grid(axis="y", alpha=0.25)
fig.tight_layout()
fig.savefig(OUT / "final_fault_throughput_comparison.png", dpi=220)
plt.close(fig)

# Export graph statistics to a small, auditable CSV.
stats_path = OUT / "final_graph_statistics.csv"
with stats_path.open("w", encoding="utf-8", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["category", "algorithm_or_scenario", "configuration", "mean_tps", "sample_sd_tps", "repeats"])
    for algorithm in ALGORITHMS:
        for config in ["baseline", "distributed"]:
            mean, sd = benchmark_stats[algorithm][config]
            writer.writerow(["algorithm_benchmark", algorithm, config, mean, sd, 3])
        for policy in POLICIES:
            mean, sd = policy_stats[algorithm][policy]
            writer.writerow(["scheduling_policy", algorithm, policy, mean, sd, 3])

print("\nFINAL EVIDENCE GRAPH GENERATION SUCCESSFUL")
print(f"Benchmark runs validated: {len(benchmark)}")
print(f"Explicit policy runs validated: {len(explicit_policy_rows)}")
print("Fault experiments validated: 2")
print("\nGenerated files:")
for path in sorted(OUT.iterdir()):
    if path.is_file():
        print(f"  {path.name} ({path.stat().st_size / 1024:.1f} KB)")
