# Cryptographic Design

## 1. Overview

The Distributed Post-Quantum Cryptographic Transaction Verification Framework separates cryptographic operations from transaction distribution.

The cryptographic layer generates key pairs, signs transaction messages and verifies signatures through a common `CryptoProvider` interface. The coordinator distributes verification jobs to workers. Workers perform verification and return verdicts.

The framework currently supports six signature algorithms:

1. Ed25519
2. ML-DSA-44
3. ML-DSA-65
4. ML-DSA-87
5. Falcon-512
6. Falcon-1024

The distribution layer does not implement cryptographic algorithms. It delegates signing and verification to the underlying libraries. The algorithm descriptions below summarize the standardized constructions; this project integrates library implementations rather than implementing those constructions independently.

## 2. Supported Algorithms and Libraries

| Algorithm | Standard / implementation | Library | Public key (bytes) | Secret key (bytes) | Signature size (bytes) |
|---|---|---|---:|---:|---:|
| Ed25519 | RFC 8032 | `cryptography` | 32 | 32 | 64 |
| ML-DSA-44 | NIST FIPS 204, Category 2 | `pqcrypto` 1.0.0 | 1312 | 2560 | 2420 |
| ML-DSA-65 | NIST FIPS 204, Category 3 | `pqcrypto` 1.0.0 | 1952 | 4032 | 3309 |
| ML-DSA-87 | NIST FIPS 204, Category 5 | `pqcrypto` 1.0.0 | 2592 | 4896 | 4627 |
| Falcon-512 | PQClean-based Falcon implementation; pre-FN-DSA | `falcon-python` | 897 | 1281 | Up to 752 |
| Falcon-1024 | PQClean-based Falcon implementation; pre-FN-DSA | `falcon-python` | 1793 | 2305 | Up to 1462 |

The ML-DSA parameter sizes correspond to FIPS 204. The Falcon values are the sizes configured and asserted by the project's provider tests.

**Falcon implementation caveat:** The project uses `falcon-python`, a PQClean-based Falcon implementation. This integration must not be described as final FN-DSA or FIPS 206 compliance.

Falcon signatures are variable-length compressed values. The signature sizes shown above are maximum supported lengths, not fixed lengths for every generated signature.

## 3. Cryptographic Mechanics

### 3.1 Ed25519

Ed25519 is an elliptic-curve digital signature scheme specified in RFC 8032.

- It uses the Edwards form of Curve25519.
- It produces deterministic signatures.
- Its security is based on the elliptic-curve discrete logarithm problem.
- A sufficiently capable fault-tolerant quantum computer running Shor's algorithm would threaten its underlying public-key security.

Ed25519 serves as the classical signature baseline in this framework.

### 3.2 ML-DSA

ML-DSA, formerly known as CRYSTALS-Dilithium, is a lattice-based digital signature algorithm standardized in NIST FIPS 204.

The framework supports three parameter sets:

- ML-DSA-44: NIST security Category 2.
- ML-DSA-65: NIST security Category 3.
- ML-DSA-87: NIST security Category 5.

Its construction uses module lattices and the Fiat-Shamir-with-aborts paradigm.

**Key generation:**
- Generate a public matrix from a seed.
- Sample short secret vectors.
- Compute the public relation involving the matrix and secret vectors.
- Encode the public and secret key material according to the parameter set.

**Signing:**
- Sample a masking vector.
- Compute intermediate values and a challenge derived using hashing.
- Construct a candidate response.
- Apply rejection-sampling checks before accepting the signature.

The rejection-sampling process can require repeated attempts, contributing to signing cost and variability.

**Verification:**
- Reconstruct the relevant intermediate value using the public key and signature.
- Recompute the challenge.
- Check the challenge relation and required bounds.

The three parameter sets trade off security strength, key sizes, signature sizes and computational cost.

The project uses the library's ML-DSA pure mode with an empty context.

### 3.3 Falcon-512 and Falcon-1024

Falcon is a lattice-based digital signature scheme based on NTRU lattices.

The framework integrates Falcon-512 and Falcon-1024 using the PQClean-based `falcon-python` package.

The adapter:

- Generates key pairs through `generate_keypair()`.
- Creates detached signatures through `detached_sign()`.
- Verifies detached signatures through `verify_detached_sign()`.
- Validates public-key and secret-key lengths.
- Accepts variable-length signatures up to the configured maximum.

The two parameter sets provide different security and performance characteristics.

This project evaluates the integrated Falcon implementations experimentally. It does not claim that this package is a FIPS 206 implementation.

## 4. Signature and Transaction Message Sizes

Every verification job carries the transaction message, public key and signature.

The approximate cryptographic payload size, calculated as public key plus signature, is:

| Algorithm | Public key + maximum signature |
|---|---:|
| Ed25519 | 96 bytes |
| ML-DSA-44 | 3732 bytes |
| ML-DSA-65 | 5261 bytes |
| ML-DSA-87 | 7219 bytes |
| Falcon-512 | 1649 bytes |
| Falcon-1024 | 3255 bytes |

Falcon payload sizes can be smaller because its compressed signatures are variable-length.

These figures exclude the transaction message, JSON structure, Base64 encoding and HTTP overhead. Actual request sizes are therefore larger.

## 5. Canonical Transaction Serialization

The framework uses Solana-style transaction descriptions rather than native Solana wire-format transactions.

A transaction description contains fields such as:

- `network`
- `tx_id`
- `nonce`
- `sender`
- `recipient`
- `amount_lamports`

The message is serialized using canonical JSON:

```python
json.dumps(
    transaction,
    sort_keys=True,
    separators=(",", ":")
).encode("utf-8")
```

This ensures consistent serialization independent of dictionary key insertion order.

**Message integrity rule:** The exact bytes signed by the coordinator are the bytes transmitted to the worker and verified by that worker. The worker does not reconstruct or re-serialize the transaction before verification.

Tampering with a signed transaction field, such as `amount_lamports`, must cause verification rejection.

These messages are not native Solana transactions. They do not implement native compact-u16 arrays, recent blockhash semantics or the complete Solana transaction wire format.

## 6. Key Management and Security

### 6.1 Private-key isolation

Key pairs are generated by the signing client inside the coordinator process.

- Secret keys remain in the coordinator-side signing object.
- Verification jobs contain public keys, not private keys.
- Workers receive public verification material and signatures.
- Request models reject unexpected fields using strict extra-field validation.
- Tests check that secret-key material is not included in workload cache files or verification requests.

The workload cache is used to maintain reproducible transaction inputs across experiments without storing private keys.

### 6.2 Signer pool

The benchmark uses a configurable signer pool, with 16 signers as the default configuration.

Using a signer pool avoids the unrelated cost of generating a distinct key pair for every transaction while still allowing each verification job to carry its corresponding public key.

The worker parses the public key for verification. The current design does not implement public-key caching.

### 6.3 Verification error handling

The provider interface distinguishes valid signatures, invalid signatures and malformed inputs.

- A valid signature returns `True`.
- A cryptographic mismatch returns `False`.
- Malformed public-key input can raise `MalformedInputError`.
- Invalid or oversized Falcon signatures are rejected.
- Provider errors must not be converted into successful verification verdicts.

The worker maps verification outcomes to ACCEPTED, REJECTED or ERROR.

No malformed-input or cryptographic-failure path should produce an ACCEPTED verdict.

## 7. Distributed Verdict and Idempotency Semantics

The coordinator and worker components use first-verdict-wins handling and worker-side idempotency mechanisms to prevent repeated dispatches from being counted as multiple independent final results.

The framework tests these behaviours as part of its distributed and fault-tolerance test coverage.

This must be distinguished from a formal exactly-once execution guarantee. Retries can cause a job to be processed more than once, even when duplicate final verdicts are suppressed.

Historical localhost fault-injection experiments covered worker crashes, dropped requests and network partitions. The final physical two-laptop evaluation covered a worker crash and a worker network partition, with 5,000 submitted jobs in each experiment. Both physical experiments completed without verdict mismatches or permanently failed jobs. These results do not establish exactly-once execution.

## 8. Library and Compliance Caveats

The framework relies on external cryptographic libraries rather than implementing the underlying signature algorithms.

Important limitations include:

- The `pqcrypto` dependency has not been independently audited as part of this project.
- No FIPS 140 cryptographic module validation is claimed.
- The Falcon integration uses a PQClean-based `falcon-python` implementation and is not claimed to be final FN-DSA or FIPS 206 compliant.
- The Phase 1 ACVP investigation identified context-length considerations for ML-DSA. The current implementation uses an empty context, so the 254-255-byte context finding is not exercised by the current workload.
- Library correctness and parameter-set compliance are not independently established merely by passing the project's tests.

The project evaluates integration behaviour, correctness and performance using the installed implementations. It is not a cryptographic certification exercise.

## 9. What Distributed Verification Does Not Provide

Distributing signature verification across workers changes where computation takes place. It does not automatically make an entire blockchain consensus protocol quantum-resistant.

A production Solana deployment would require separate analysis of:

- Transaction and account-ownership signature schemes.
- Validator identity and vote-signing keys.
- Proof of History and other consensus-related cryptographic mechanisms.
- RPC, TLS and network authentication.
- Transaction serialization and packet-size constraints.
- Key migration, compatibility and protocol-level deployment.

The framework is an experimental distributed verification system, not a production Solana validator implementation.
