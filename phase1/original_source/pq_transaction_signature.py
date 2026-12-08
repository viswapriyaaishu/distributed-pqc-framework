
import json
from pqcrypto.sign import ml_dsa_44, ml_dsa_65, ml_dsa_87


ALGORITHMS = {
    "ML-DSA-44": ml_dsa_44,
    "ML-DSA-65": ml_dsa_65,
    "ML-DSA-87": ml_dsa_87,
}


def canonical_transaction(transaction):
    return json.dumps(
        transaction,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def run_signature_test(
    algorithm_name="ML-DSA-44",
    algorithm=ml_dsa_44,
):
    transaction = {
        "network": "local-solana-validator",
        "sender": "D8tUKgxXJyG2bPHbFTvwuHGo1zJWqVFGu2yAJ7yJJoTV",
        "recipient": "61TATxo6JjXxkKjjr8rqThWXUJdU5u33qwyThd7T7UDa",
        "amount_lamports": 1_000_000_000,
    }

    message = canonical_transaction(transaction)
    public_key, secret_key = algorithm.keygen()
    signature = algorithm.sign(secret_key, message)

    # Verify the original, unmodified transaction description.
    try:
        algorithm.verify(public_key, message, signature)
        original_accepted = True
    except Exception:
        original_accepted = False

    # Change the amount without generating a new signature.
    tampered = {
        **transaction,
        "amount_lamports": 2_000_000_000,
    }

    try:
        algorithm.verify(
            public_key,
            canonical_transaction(tampered),
            signature,
        )
        modified_rejected = False
    except Exception:
        modified_rejected = True

    passed = original_accepted and modified_rejected

    return {
        "algorithm": algorithm_name,
        "original_signature_accepted": original_accepted,
        "modified_transaction_rejected": modified_rejected,
        "message_bytes": len(message),
        "public_key_bytes": len(public_key),
        "secret_key_bytes": len(secret_key),
        "signature_bytes": len(signature),
        "status": "PASS" if passed else "FAIL",
    }


def run_all_signature_tests():
    return [
        run_signature_test(name, algorithm)
        for name, algorithm in ALGORITHMS.items()
    ]


def main():
    print("=== Post-Quantum Transaction Signature Tests ===")
    print("Scope: Canonical JSON transaction descriptions")
    print("Note: Not native Solana serialized transactions.")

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

    all_passed = all(
        result["status"] == "PASS"
        for result in results
    )

    print("\n=== FINAL SUMMARY ===")
    for result in results:
        print(f"{result['algorithm']}: {result['status']}")

    print("Overall result:", "PASS" if all_passed else "FAIL")

    if not all_passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
