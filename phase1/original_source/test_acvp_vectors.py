import hashlib
import json
from pathlib import Path
from datetime import datetime

from pqcrypto import HashAlgorithm
from pqcrypto.sign import ml_dsa_44, ml_dsa_65, ml_dsa_87


BASE = Path(__file__).resolve().parent
PROMPT = BASE / "test_vectors" / "ML-DSA-sigVer-FIPS204-prompt.json"
EXPECTED = BASE / "test_vectors" / "ML-DSA-sigVer-FIPS204-expectedResults.json"
REPORT = BASE / "acvp_test_report_corrected.txt"

IMPLEMENTATIONS = {
    "ML-DSA-44": ml_dsa_44,
    "ML-DSA-65": ml_dsa_65,
    "ML-DSA-87": ml_dsa_87,
}

HASHES = {
    "SHA2-224": ("sha224", HashAlgorithm.Sha224),
    "SHA2-256": ("sha256", HashAlgorithm.Sha256),
    "SHA2-384": ("sha384", HashAlgorithm.Sha384),
    "SHA2-512": ("sha512", HashAlgorithm.Sha512),
    "SHA2-512/224": ("sha512_224", HashAlgorithm.Sha512_224),
    "SHA2-512/256": ("sha512_256", HashAlgorithm.Sha512_256),
    "SHA3-224": ("sha3_224", HashAlgorithm.Sha3_224),
    "SHA3-256": ("sha3_256", HashAlgorithm.Sha3_256),
    "SHA3-384": ("sha3_384", HashAlgorithm.Sha3_384),
    "SHA3-512": ("sha3_512", HashAlgorithm.Sha3_512),
    "SHAKE-128": (None, HashAlgorithm.Shake128),
    "SHAKE-256": (None, HashAlgorithm.Shake256),
}


def load_json(path):
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def hash_message(message, algorithm_name):
    """Diagnostic pre-hashing for the library's HashML-DSA API."""
    if algorithm_name not in HASHES:
        raise ValueError(f"Unsupported hash algorithm: {algorithm_name}")

    hashlib_name, _ = HASHES[algorithm_name]

    if hashlib_name is not None:
        return hashlib.new(hashlib_name, message).digest()

    # Diagnostic output lengths; verify against the applicable
    # ACVP/specification requirements before claiming conformance.
    if algorithm_name == "SHAKE-128":
        return hashlib.shake_128(message).digest(32)

    if algorithm_name == "SHAKE-256":
        return hashlib.shake_256(message).digest(64)

    raise ValueError(f"Unsupported hash algorithm: {algorithm_name}")


def main():
    prompt = load_json(PROMPT)
    expected = load_json(EXPECTED)

    expected_groups = {
        group["tgId"]: group
        for group in expected["testGroups"]
    }

    lines = []
    total = 0
    matched = 0
    skipped = 0
    mismatches = []

    lines.append("ACVP ML-DSA external verification diagnostic")
    lines.append(f"Run time: {datetime.now().astimezone().isoformat()}")
    lines.append("Mode: pure verification plus diagnostic pre-hashing")
    lines.append("")

    for group in prompt["testGroups"]:
        group_id = group["tgId"]
        parameter = group.get("parameterSet")
        interface = group.get("signatureInterface")
        prehash = group.get("preHash", "pure")

        if interface != "external":
            lines.append(
                f"Group {group_id}: SKIPPED (internal interface)"
            )
            skipped += len(group.get("tests", []))
            continue

        implementation = IMPLEMENTATIONS.get(parameter)
        expected_group = expected_groups.get(group_id)

        if implementation is None or expected_group is None:
            lines.append(
                f"Group {group_id}: SKIPPED (missing implementation "
                "or expected results)"
            )
            skipped += len(group.get("tests", []))
            continue

        expected_tests = {
            test["tcId"]: test["testPassed"]
            for test in expected_group["tests"]
        }

        group_total = 0
        group_matched = 0

        for test in group["tests"]:
            tc_id = test["tcId"]

            if tc_id not in expected_tests:
                continue

            expected_pass = expected_tests[tc_id]
            actual_pass = False
            error = ""

            try:
                public_key = bytes.fromhex(test["pk"])
                signature = bytes.fromhex(test["signature"])
                message = bytes.fromhex(test.get("message", ""))
                context = bytes.fromhex(test.get("context", ""))

                kwargs = {"context": context}

                if prehash == "preHash":
                    hash_name = test["hashAlg"]
                    _, hash_enum = HASHES[hash_name]

                    # The installed API's HashML-DSA path expects
                    # the message digest, as confirmed by our
                    # tcId 21 diagnostic experiment.
                    message = hash_message(message, hash_name)
                    kwargs["hash_algorithm"] = hash_enum

                implementation.verify(
                    public_key,
                    message,
                    signature,
                    **kwargs,
                )
                actual_pass = True

            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"

            total += 1
            group_total += 1

            if actual_pass == expected_pass:
                matched += 1
                group_matched += 1
            else:
                mismatches.append(
                    (
                        group_id,
                        tc_id,
                        parameter,
                        prehash,
                        expected_pass,
                        actual_pass,
                        error,
                    )
                )

        lines.append(
            f"Group {group_id} | {parameter} | {prehash} | "
            f"{group_matched}/{group_total} matched"
        )

    lines.append("")
    lines.append(f"TOTAL: {matched}/{total} expected outcomes matched")
    lines.append(f"MISMATCHES: {len(mismatches)}")
    lines.append(f"SKIPPED TESTS: {skipped}")
    lines.append("")

    if mismatches:
        lines.append("Mismatch details:")

        for (
            group_id,
            tc_id,
            parameter,
            prehash,
            expected_pass,
            actual_pass,
            error,
        ) in mismatches:
            lines.append(
                f"Group {group_id}, tcId {tc_id}, {parameter}, "
                f"{prehash}: expected={expected_pass}, "
                f"actual={actual_pass}, error={error}"
            )

    lines.append("")
    lines.append("Limitations:")
    lines.append(
        "- SHAKE output lengths in this diagnostic require "
        "confirmation against the applicable ACVP requirements."
    )
    lines.append(
        "- Internal-interface groups are not tested by this runner."
    )
    lines.append(
        "- Matching expected outcomes does not establish formal "
        "FIPS validation or FIPS 140 validation."
    )

    report_text = "\n".join(lines) + "\n"
    REPORT.write_text(report_text, encoding="utf-8")
    print(report_text)
    print(f"Report saved to: {REPORT}")


if __name__ == "__main__":
    main()