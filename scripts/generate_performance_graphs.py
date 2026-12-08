import csv
from pathlib import Path
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]

SUITES = {
    "1000": ROOT / "results/suites/phase2_six_algorithms_1000_fixed/suite_medians.csv",
    "5000": ROOT / "results/suites/phase2_six_algorithms_5000_fixed/suite_medians.csv",
}

OUT = ROOT / "results/figures"
OUT.mkdir(parents=True, exist_ok=True)

METRICS = {
    "throughput_tps_median": ("Throughput", "Transactions per second", "throughput"),
    "duration_s_median": ("Execution Duration", "Seconds", "duration"),
    "speedup_median": ("Speedup", "Speedup factor", "speedup"),
    "parallel_efficiency_median": ("Parallel Efficiency", "Efficiency", "efficiency"),
}

def load_csv(path):
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    algorithms = {r["algorithm"] for r in rows}
    expected = len(algorithms) * 4
    if len(rows) != expected:
        raise ValueError(
            f"{path}: expected {expected} rows "
            f"({len(algorithms)} algorithms x 4 worker configurations), "
            f"found {len(rows)}"
        )

    return rows

data = {size: load_csv(path) for size, path in SUITES.items()}

algorithms = sorted({r["algorithm"] for rows in data.values() for r in rows}, key=lambda name: (["Ed25519", "ML-DSA-44", "ML-DSA-65", "ML-DSA-87", "Falcon-512", "Falcon-1024"].index(name) if name in ["Ed25519", "ML-DSA-44", "ML-DSA-65", "ML-DSA-87", "Falcon-512", "Falcon-1024"] else 999, name))
configurations = [0, 1, 2, 3]

# Generate four metric graphs for each workload size.
for size, rows in data.items():
    for column, (title, ylabel, filename) in METRICS.items():
        fig, ax = plt.subplots(figsize=(11, 6))

        plotted_configs = [1, 2, 3] if filename in ("speedup", "efficiency") else configurations
        width = 0.8 / len(plotted_configs)
        x = list(range(len(algorithms)))

        for index, workers in enumerate(plotted_configs):
            values = []

            for algorithm in algorithms:
                match = next(
                    r for r in rows
                    if r["algorithm"] == algorithm
                    and int(r["workers"]) == workers
                )
                raw = match[column].strip()
                values.append(float(raw) if raw else 0.0)

            positions = [v + (index - (len(plotted_configs) - 1) / 2) * width for v in x]
            label = "Local baseline" if workers == 0 else f"{workers} worker(s)"
            ax.bar(positions, values, width=width, label=label)

        ax.set_title(f"{title} Comparison – {size} Transactions")
        ax.set_xlabel("Signature Algorithm")
        ax.set_ylabel(ylabel)
        ax.set_xticks(x)
        ax.set_xticklabels(algorithms)
        ax.legend()
        ax.grid(axis="y", alpha=0.25)
        fig.tight_layout()

        output = OUT / f"{filename}_{size}.png"
        fig.savefig(output, dpi=200, bbox_inches="tight")
        plt.close(fig)
        print(f"Created: {output.relative_to(ROOT)}")

print(f"\nSuccessfully generated six-algorithm graphs in: {OUT}")




# Cross-workload throughput comparison (six algorithms).
fig, ax = plt.subplots(figsize=(13, 7))

worker_counts = [1, 2, 3]
workload_sizes = ["1000", "5000"]
x = list(range(len(algorithms)))
bar_width = 0.8 / (len(worker_counts) * len(workload_sizes))

for size_index, size in enumerate(workload_sizes):
    rows = data[size]

    for worker_index, workers in enumerate(worker_counts):
        values = []

        for algorithm in algorithms:
            match = next(
                r for r in rows
                if r["algorithm"] == algorithm
                and int(r["workers"]) == workers
            )
            values.append(float(match["throughput_tps_median"]))

        offset = (
            size_index * len(worker_counts) + worker_index
            - (len(worker_counts) * len(workload_sizes) - 1) / 2
        ) * bar_width

        positions = [v + offset for v in x]

        ax.bar(
            positions,
            values,
            width=bar_width,
            label=f"{size} transactions, {workers} worker(s)"
        )

ax.set_title("Throughput Comparison Across Workload Sizes")
ax.set_xlabel("Signature Algorithm")
ax.set_ylabel("Throughput (transactions per second)")
ax.set_xticks(x)
ax.set_xticklabels(algorithms)
ax.legend()
ax.grid(axis="y", alpha=0.25)
fig.tight_layout()

output = OUT / "throughput_workload_comparison.png"
fig.savefig(output, dpi=200, bbox_inches="tight")
plt.close(fig)

print(f"Created: {output.relative_to(ROOT)}")
