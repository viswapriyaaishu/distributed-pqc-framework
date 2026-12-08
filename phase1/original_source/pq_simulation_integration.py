
import json
from datetime import datetime, timezone
from pathlib import Path

from pq_transaction_signature import run_all_signature_tests

PROJECT = Path(__file__).resolve().parent
REPORT_FILE = PROJECT / "pq_verification_report.json"


def main():
    print("=== Post-Quantum Transaction Verification ===")
    report = {
        "algorithm": "ML-DSA-44, ML-DSA-65, ML-DSA-87",
        "test": "transaction-description signature verification",
        "native_solana_transaction_verified": False,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }

    try:
        results = run_all_signature_tests()

        for result in results:
            print(f"\n--- {result['algorithm']} ---")
            print(
                "Original transaction:",
                "ACCEPTED"
                if result["original_signature_accepted"]
                else "REJECTED",
            )
            print(
                "Modified transaction:",
                "REJECTED"
                if result["modified_transaction_rejected"]
                else "ACCEPTED",
            )
            print(f"Message bytes: {result['message_bytes']}")
            print(f"Public key bytes: {result['public_key_bytes']}")
            print(f"Secret key bytes: {result['secret_key_bytes']}")
            print(f"Signature bytes: {result['signature_bytes']}")
            print(f"Result: {result['status']}")

        passed = all(
            result["status"] == "PASS" for result in results
        )

        report["variants"] = results
        report["status"] = "PASS" if passed else "FAIL"

    except Exception as exc:
        report["status"] = "FAIL"
        report["error"] = str(exc)
        print(f"\nVerification test failed: {exc}")

    REPORT_FILE.write_text(
        json.dumps(report, indent=2) + "\n",
        encoding="utf-8",
    )

    print("\n--- FINAL SUMMARY ---")
    for result in report.get("variants", []):
        print(f"{result['algorithm']}: {result['status']}")

    print("Native Solana transaction verified: NO")
    print(f"Integration check: {report['status']}")
    print(f"\nReport saved to: {REPORT_FILE}")
    print("Note: These tests use canonical JSON transaction descriptions,")
    print("not Solana's native serialized transactions.")

    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
