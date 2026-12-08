import csv
import json
import os
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import cryptography
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pqcrypto.sign import ml_dsa_44, ml_dsa_65, ml_dsa_87


PROJECT_DIR = Path(__file__).resolve().parent
CSV_FILE = PROJECT_DIR / "benchmark_results.csv"
META_FILE = PROJECT_DIR / "benchmark_environment.json"

MESSAGE = b"Post-Quantum Cryptography for Solana Transactions"
WARMUPS = 10
BATCHES = 15
ITERATIONS_PER_BATCH = 100


def ed_keygen():
    private = Ed25519PrivateKey.generate()
    return private, private.public_key()


def ed_sign(keys):
    return keys[0].sign(MESSAGE)


def ed_verify(keys, signature):
    keys[1].verify(signature, MESSAGE)


def make_mldsa_functions(module):
    def keygen():
        public, secret = module.keygen()
        return public, secret

    def sign(keys):
        return module.sign(keys[1], MESSAGE)

    def verify(keys, signature):
        return module.verify(keys[0], MESSAGE, signature)

    return keygen, sign, verify


def measure(operation):
    for _ in range(WARMUPS):
        operation()

    batch_means = []

    for _ in range(BATCHES):
        samples = []
        for _ in range(ITERATIONS_PER_BATCH):
            start = time.perf_counter_ns()
            operation()
            elapsed = time.perf_counter_ns() - start
            samples.append(elapsed / 1_000_000)
        batch_means.append(statistics.mean(samples))

    return {
        "mean_ms": statistics.mean(batch_means),
        "median_batch_mean_ms": statistics.median(batch_means),
        "batch_mean_sd_ms": statistics.stdev(batch_means),
        "min_batch_mean_ms": min(batch_means),
        "max_batch_mean_ms": max(batch_means),
    }


def run_algorithm(name, keygen, sign, verify, public_key_bytes, secret_key_bytes):
    print(f"\nBenchmarking {name}...")

    for _ in range(WARMUPS):
        keygen()

    keys = keygen()
    signature = sign(keys)

    # Correctness checks happen before timing.
    verify(keys, signature)

    try:
        verify(keys, sign(keys))
    except Exception as error:
        raise RuntimeError(f"{name}: valid signature test failed") from error

    try:
        if name == "Ed25519":
            verify(keys, signature + b"x")
        else:
            verify(keys, signature[:-1] + bytes([signature[-1] ^ 1]))
    except Exception:
        tampered_signature_rejected = True
    else:
        tampered_signature_rejected = False

    if not tampered_signature_rejected:
        raise RuntimeError(f"{name}: tampered signature was accepted")

    results = {
        "algorithm": name,
        "batches": BATCHES,
        "iterations_per_batch": ITERATIONS_PER_BATCH,
        "warmup_operations": WARMUPS,
        "public_key_bytes": public_key_bytes,
        "secret_key_bytes": secret_key_bytes,
        "signature_bytes": len(signature),
        "valid_signature_accepted": True,
        "tampered_signature_rejected": tampered_signature_rejected,
    }

    operations = {
        "keygen": keygen,
        "sign": lambda: sign(keys),
        "verify": lambda: verify(keys, signature),
    }

    for operation_name, operation in operations.items():
        measured = measure(operation)
        for metric_name, value in measured.items():
            results[f"{operation_name}_{metric_name}"] = round(value, 6)

    print(f"  Public key: {public_key_bytes} bytes")
    print(f"  Secret key: {secret_key_bytes} bytes")
    print(f"  Signature:  {len(signature)} bytes")

    for operation_name in operations:
        print(
            f"  {operation_name}: median batch mean "
            f"{results[operation_name + '_median_batch_mean_ms']} ms "
            f"(batch SD {results[operation_name + '_batch_mean_sd_ms']} ms)"
        )

    return results


def main():
    ed_private, ed_public = ed_keygen()
    ed_public_bytes = ed_public.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )

    algorithms = [
        (
            "Ed25519",
            ed_keygen,
            ed_sign,
            ed_verify,
            len(ed_public_bytes),
            32,
        ),
    ]

    for name, module in [
        ("ML-DSA-44", ml_dsa_44),
        ("ML-DSA-65", ml_dsa_65),
        ("ML-DSA-87", ml_dsa_87),
    ]:
        keygen, sign, verify = make_mldsa_functions(module)
        public_key, secret_key = module.keygen()
        algorithms.append(
            (name, keygen, sign, verify, len(public_key), len(secret_key))
        )

    results = [
        run_algorithm(name, keygen, sign, verify, pk_size, sk_size)
        for name, keygen, sign, verify, pk_size, sk_size in algorithms
    ]

    # Write results only after every algorithm finishes successfully.
    with CSV_FILE.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)

    environment = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_model": platform.processor(),
        "logical_cpu_count": os.cpu_count(),
        "cryptography_version": cryptography.__version__,
        "pqcrypto_version": "1.0.0",
        "message_bytes": len(MESSAGE),
        "warmups_per_operation": WARMUPS,
        "batches": BATCHES,
        "iterations_per_batch": ITERATIONS_PER_BATCH,
        "algorithms": [row["algorithm"] for row in results],
        "notes": [
            "Local cryptographic microbenchmark; not a network or Solana throughput test.",
            "Signing and verification reuse a key pair.",
            "Timing includes Python wrapper and library overhead.",
            "Implementation provenance and formal validation status are documented separately.",
        ],
    }

    META_FILE.write_text(json.dumps(environment, indent=2), encoding="utf-8")

    print(f"\nCSV results: {CSV_FILE}")
    print(f"Environment metadata: {META_FILE}")
    print("\nBenchmark completed successfully.")


if __name__ == "__main__":
    main()




