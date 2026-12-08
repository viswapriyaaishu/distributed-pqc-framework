
import csv
import html
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
BENCHMARK_FILE = PROJECT / "benchmark_results.csv"
CSV_FILE = PROJECT / "transaction_simulation.csv"
SVG_FILE = PROJECT / "transaction_simulation.svg"

TRANSACTION_COUNTS = [100, 1000, 10000, 100000]
SIGNATURES_PER_TX = [1, 2, 4]
IDEALIZED_WORKERS = [1, 4, 8]


def load_benchmarks():
    with BENCHMARK_FILE.open(
        "r", newline="", encoding="utf-8-sig"
    ) as file:
        return {
            row["algorithm"]: row
            for row in csv.DictReader(file)
        }


def simulate(benchmarks):
    rows = []

    for algorithm, benchmark in benchmarks.items():
        signature_bytes = int(benchmark["signature_bytes"])
        verify_ms = float(
            benchmark["verify_median_batch_mean_ms"]
        )

        for tx_count in TRANSACTION_COUNTS:
            for signatures_per_tx in SIGNATURES_PER_TX:
                total_signatures = tx_count * signatures_per_tx
                payload_bytes = total_signatures * signature_bytes
                serial_seconds = total_signatures * verify_ms / 1000

                for workers in IDEALIZED_WORKERS:
                    rows.append({
                        "algorithm": algorithm,
                        "transactions": tx_count,
                        "signatures_per_transaction": signatures_per_tx,
                        "total_signatures": total_signatures,
                        "signature_bytes_each": signature_bytes,
                        "signature_payload_bytes": payload_bytes,
                        "signature_payload_kib": round(
                            payload_bytes / 1024, 3
                        ),
                        "idealized_workers": workers,
                        "serial_verify_seconds": round(
                            serial_seconds, 6
                        ),
                        "idealized_parallel_verify_seconds": round(
                            serial_seconds / workers, 6
                        ),
                    })

    return rows


def write_csv(rows):
    with CSV_FILE.open(
        "w", newline="", encoding="utf-8"
    ) as file:
        writer = csv.DictWriter(
            file, fieldnames=list(rows[0].keys())
        )
        writer.writeheader()
        writer.writerows(rows)


def write_svg(benchmarks):
    # Show signature payload and estimated serial verification time
    # for 10,000 transactions with one signature each.
    # These are extrapolations from local cryptographic benchmarks,
    # not measurements of Solana validator performance.

    values = []

    for algorithm, benchmark in benchmarks.items():
        count = 10000
        verify_ms = float(
            benchmark["verify_median_batch_mean_ms"]
        )
        signature_bytes = int(benchmark["signature_bytes"])

        values.append({
            "algorithm": algorithm,
            "payload_kib": count * signature_bytes / 1024,
            "verify_seconds": count * verify_ms / 1000,
        })

    width, height = 1200, 490

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<style>'
        'text{font-family:Arial,sans-serif;fill:#222}'
        '.title{font-size:22px;font-weight:bold}'
        '.label{font-size:14px}'
        '.note{font-size:12px;fill:#555}'
        '</style>',
        '<text x="30" y="35" class="title">'
        'Signature Payload and Verification-Time Estimates</text>',
    ]

    panels = [
        {
            "x": 45,
            "width": 520,
            "title": "Signature payload (KiB)",
            "key": "payload_kib",
            "max": max(v["payload_kib"] for v in values),
            "format": lambda x: f"{x:,.1f}",
        },
        {
            "x": 635,
            "width": 520,
            "title": "Estimated serial verification time (s)",
            "key": "verify_seconds",
            "max": max(v["verify_seconds"] for v in values),
            "format": lambda x: f"{x:.2f}",
        },
    ]

    colors = {
        "Ed25519": "#3984D6",
        "ML-DSA-44": "#16A085",
        "ML-DSA-65": "#E39B36",
        "ML-DSA-87": "#9368C8",
    }

    for panel in panels:
        x0 = panel["x"]
        chart_top = 115
        chart_height = 250
        chart_width = panel["width"]
        slot_width = chart_width / len(values)
        bar_width = min(70, slot_width * 0.55)

        parts.append(
            f'<text x="{x0}" y="78" class="label">'
            f'{html.escape(panel["title"])}</text>'
        )

        parts.append(
            f'<line x1="{x0}" y1="{chart_top + chart_height}" '
            f'x2="{x0 + chart_width}" '
            f'y2="{chart_top + chart_height}" stroke="#555"/>'
        )

        for index, item in enumerate(values):
            center_x = x0 + slot_width * (index + 0.5)
            bar_x = center_x - bar_width / 2
            value = item[panel["key"]]

            bar_height = (
                value / panel["max"] * chart_height
                if panel["max"] else 0
            )

            bar_y = chart_top + chart_height - bar_height
            color = colors.get(item["algorithm"], "#777777")

            parts.append(
                f'<rect x="{bar_x:.2f}" y="{bar_y:.2f}" '
                f'width="{bar_width:.2f}" '
                f'height="{bar_height:.2f}" fill="{color}"/>'
            )

            parts.append(
                f'<text x="{center_x:.2f}" '
                f'y="{max(chart_top - 5, bar_y - 8):.2f}" '
                f'text-anchor="middle" class="label">'
                f'{panel["format"](value)}</text>'
            )

            parts.append(
                f'<text x="{center_x:.2f}" '
                f'y="{chart_top + chart_height + 24}" '
                f'text-anchor="middle" class="label">'
                f'{html.escape(item["algorithm"])}</text>'
            )

    parts.append(
        '<text x="30" y="420" class="label">'
        'Workload: 10,000 transactions x 1 signature each'
        '</text>'
    )

    parts.append(
        '<text x="30" y="445" class="note">'
        'Verification estimates use local benchmark timings; '
        'not Solana validator measurements.'
        '</text>'
    )

    parts.append('</svg>')

    SVG_FILE.write_text("\n".join(parts), encoding="utf-8")


def main():
    benchmarks = load_benchmarks()
    rows = simulate(benchmarks)

    write_csv(rows)
    write_svg(benchmarks)

    print("Simulation completed.")
    print(f"Scenarios generated: {len(rows)}")
    print(f"CSV: {CSV_FILE}")
    print(f"Graph: {SVG_FILE}")

    print(
        "\nExample: 10,000 transactions, one signature each"
    )

    for algorithm, benchmark in benchmarks.items():
        count = 10000
        payload_kib = (
            count * int(benchmark["signature_bytes"]) / 1024
        )

        serial_seconds = (
            count
            * float(benchmark["verify_median_batch_mean_ms"])
            / 1000
        )

        print(
            f"{algorithm}: {payload_kib:,.2f} KiB signature payload; "
            f"{serial_seconds:.3f} s estimated serial verification; "
            f"{serial_seconds / 4:.3f} s idealized "
            "4-worker verification estimate"
        )

    print(
        "\nCaution: Parallel estimates assume perfect scaling. "
        "They do not represent real Solana validator performance."
    )


if __name__ == "__main__":
    main()
