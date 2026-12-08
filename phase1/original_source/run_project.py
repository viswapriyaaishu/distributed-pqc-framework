import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
SCRIPTS = [
    "transaction_simulator.py",
    "pq_simulation_integration.py",
]


def main():
    for script in SCRIPTS:
        print(f"\n{'=' * 12} Running {script} {'=' * 12}")
        result = subprocess.run(
            [sys.executable, str(PROJECT / script)],
            cwd=PROJECT,
            check=False,
        )

        if result.returncode != 0:
            print(f"\nFAILED: {script} (exit code {result.returncode})")
            raise SystemExit(result.returncode)

    print("\nAll project checks completed successfully.")
    print("Performance estimates and signature-test reports remain separate.")


if __name__ == "__main__":
    main()
