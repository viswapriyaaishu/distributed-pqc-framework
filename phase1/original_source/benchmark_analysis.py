
import csv
import html
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
INPUT = PROJECT / "benchmark_results.csv"
TIMING_SVG = PROJECT / "benchmark_timing.svg"
SIZE_SVG = PROJECT / "benchmark_sizes.svg"

COLORS = {
    "Ed25519": "#3984D6",
    "ML-DSA-44": "#16A085",
    "ML-DSA-65": "#E39B36",
    "ML-DSA-87": "#9368C8",
}


def load_results():
    with INPUT.open(
        "r", newline="", encoding="utf-8-sig"
    ) as file:
        return list(csv.DictReader(file))


def number(row, key):
    return float(row[key])


def print_table(rows):
    print("\n" + "=" * 112)
    print("LOCAL CRYPTOGRAPHIC BENCHMARKS")
    print("=" * 112)
    print(
        f"{'Algorithm':<13}"
        f"{'Keygen ms':>12}"
        f"{'Keygen SD':>12}"
        f"{'Sign ms':>12}"
        f"{'Sign SD':>12}"
        f"{'Verify ms':>13}"
        f"{'Verify SD':>13}"
    )
    print("-" * 112)

    for r in rows:
        print(
            f"{r['algorithm']:<13}"
            f"{number(r, 'keygen_median_batch_mean_ms'):>12.4f}"
            f"{number(r, 'keygen_batch_mean_sd_ms'):>12.4f}"
            f"{number(r, 'sign_median_batch_mean_ms'):>12.4f}"
            f"{number(r, 'sign_batch_mean_sd_ms'):>12.4f}"
            f"{number(r, 'verify_median_batch_mean_ms'):>13.4f}"
            f"{number(r, 'verify_batch_mean_sd_ms'):>13.4f}"
        )

    print("\nKEY AND SIGNATURE SIZES / CORRECTNESS")
    print("-" * 94)
    print(
        f"{'Algorithm':<13}"
        f"{'Public B':>12}"
        f"{'Secret B':>12}"
        f"{'Signature B':>15}"
        f"{'Valid accepted':>18}"
        f"{'Tamper rejected':>19}"
    )
    print("-" * 94)

    for r in rows:
        print(
            f"{r['algorithm']:<13}"
            f"{int(r['public_key_bytes']):>12,}"
            f"{int(r['secret_key_bytes']):>12,}"
            f"{int(r['signature_bytes']):>15,}"
            f"{r['valid_signature_accepted']:>18}"
            f"{r['tampered_signature_rejected']:>19}"
        )

    first = rows[0]
    print("\nBENCHMARK SETUP")
    print(f"Batches: {first['batches']}")
    print(f"Iterations per batch: {first['iterations_per_batch']}")
    print(f"Warm-up operations: {first['warmup_operations']}")
    print("Timing values: median of batch means, in milliseconds.")
    print("SD values: standard deviation of batch means.")
    print("These are local cryptographic measurements, not Solana validator timings.")


def make_svg(filename, title, panels, rows):
    width, height = 1400, 850
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<style>'
        'text{font-family:Arial,sans-serif;fill:#222}'
        '.main{font-size:25px;font-weight:bold}'
        '.heading{font-size:17px;font-weight:bold}'
        '.label{font-size:14px}'
        '.note{font-size:13px;fill:#555}'
        '</style>',
        f'<text x="35" y="42" class="main">{html.escape(title)}</text>',
    ]

    panel_positions = [
        (45, 100), (725, 100),
        (45, 445), (725, 445),
    ]
    panel_width = 620
    chart_height = 220

    for panel, (x0, y0) in zip(panels, panel_positions):
        panel_title = panel["title"]
        key = panel["key"]
        values = [number(r, key) for r in rows]
        max_value = max(values) or 1

        parts.append(
            f'<text x="{x0}" y="{y0}" class="heading">'
            f'{html.escape(panel_title)}</text>'
        )

        chart_top = y0 + 35
        baseline = chart_top + chart_height
        slot = panel_width / len(rows)
        bar_width = 65

        parts.append(
            f'<line x1="{x0}" y1="{baseline}" '
            f'x2="{x0 + panel_width}" y2="{baseline}" '
            f'stroke="#777"/>'
        )

        for i, row in enumerate(rows):
            value = number(row, key)
            center = x0 + slot * (i + 0.5)
            bar_height = value / max_value * chart_height
            bar_y = baseline - bar_height
            color = COLORS.get(row["algorithm"], "#777")

            parts.append(
                f'<rect x="{center - bar_width / 2:.1f}" '
                f'y="{bar_y:.1f}" width="{bar_width}" '
                f'height="{bar_height:.1f}" fill="{color}"/>'
            )

            value_label = (
                f"{value:,.0f}" if panel.get("integer")
                else f"{value:.4f}"
            )

            parts.append(
                f'<text x="{center:.1f}" y="{max(chart_top - 5, bar_y - 8):.1f}" '
                f'text-anchor="middle" class="label">'
                f'{value_label}</text>'
            )

            parts.append(
                f'<text x="{center:.1f}" y="{baseline + 23}" '
                f'text-anchor="middle" class="label">'
                f'{html.escape(row["algorithm"])}</text>'
            )

    parts.extend([
        '<text x="35" y="800" class="note">'
        'Timing results are local cryptographic benchmarks; '
        'not Solana validator measurements.</text>',
        '</svg>',
    ])

    filename.write_text("\n".join(parts), encoding="utf-8")


def main():
    rows = load_results()

    if not rows:
        raise ValueError("benchmark_results.csv contains no results.")

    print_table(rows)

    make_svg(
        TIMING_SVG,
        "Cryptographic Performance Comparison",
        [
            {"title": "Key generation time (ms)",
             "key": "keygen_median_batch_mean_ms"},
            {"title": "Signing time (ms)",
             "key": "sign_median_batch_mean_ms"},
            {"title": "Verification time (ms)",
             "key": "verify_median_batch_mean_ms"},
            {"title": "Signature size (bytes)",
             "key": "signature_bytes", "integer": True},
        ],
        rows,
    )

    make_svg(
        SIZE_SVG,
        "Key and Signature Size Comparison",
        [
            {"title": "Public key size (bytes)",
             "key": "public_key_bytes", "integer": True},
            {"title": "Secret key size (bytes)",
             "key": "secret_key_bytes", "integer": True},
            {"title": "Signature size (bytes)",
             "key": "signature_bytes", "integer": True},
            {"title": "Verification time (ms)",
             "key": "verify_median_batch_mean_ms"},
        ],
        rows,
    )

    print("\nGenerated graphs:")
    print(f"Timing and signature comparison: {TIMING_SVG}")
    print(f"Key and signature sizes: {SIZE_SVG}")


if __name__ == "__main__":
    main()
