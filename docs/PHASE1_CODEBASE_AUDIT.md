# Phase 1 Codebase Audit

Audit of `pq-solana-source.zip` (Phase 1) performed before any Phase 2 code was written.
Original files are preserved **byte-for-byte** in `phase1/original_source/`. Nothing in Phase 1 was edited, deleted or overwritten.

## 1. Inventory (11 files, ~54 KB)

| File | Lines | Role |
|---|---|---|
| `pq_transaction_signature.py` | 123 | Canonical JSON transaction description, ML-DSA sign/verify helpers, tamper test |
| `benchmark.py` | 219 | Local crypto microbenchmark (keygen/sign/verify) for Ed25519 + ML-DSA-44/65/87; writes CSV + environment JSON |
| `benchmark_analysis.py` | 220 | Reads benchmark CSV, produces SVG plots / analysis |
| `transaction_simulator.py` | 251 | 144-scenario payload-size and **idealised** verification-time estimator (writes `transaction_simulation.csv/.svg`) |
| `pq_simulation_integration.py` | 76 | Sign -> verify -> tamper -> reject integration check for the 3 ML-DSA variants; writes `pq_verification_report.json` |
| `test_pq_transaction_signature.py` | 48 | 5 `unittest` tests |
| `test_acvp_vectors.py` | 222 | NIST ACVP vector diagnostic runner |
| `run_project.py` | 30 | Convenience runner for the scripts above |
| `solana_rpc_check.py` | 26 | Network probe of a Solana RPC endpoint (needs internet) |
| `README.md`, `implementation_notes.txt` | - | Documentation, `pqcrypto` wheel provenance and ACVP findings |

**Not contained in the ZIP:** generated outputs (`benchmark_results.csv`, SVGs, JSON reports) and the ACVP vector files. The deck (`Final_Presentation.pdf`) shows the team's original results; these were transcribed into `results/phase1_original_slides/phase1_slide_results.json`.

## 2. Existing cryptographic APIs

* **Ed25519:** `cryptography.hazmat.primitives.asymmetric.ed25519` (`Ed25519PrivateKey.generate`, `.sign`, `Ed25519PublicKey.verify` raises `InvalidSignature`).
* **ML-DSA:** `pqcrypto.sign.ml_dsa_44 / ml_dsa_65 / ml_dsa_87` **version 1.0.0**: `keygen() -> (pk, sk)`, `sign(sk, message) -> sig`, `verify(pk, message, sig)` which *returns normally on success and raises `pqcrypto.InvalidSignatureError`* on failure. **Argument order differs from the Phase 2 `CryptoProvider` interface** (`verify(message, signature, public_key)`); the adapter handles this.
* **Compatibility finding:** the pinned `pqcrypto==1.0.0` installs and works unchanged on Linux/Python 3.12 (this audit) and, per `implementation_notes.txt`, on Windows x86-64 (`cp39-abi3` wheel). **No API incompatibility was found, so no library migration was performed and none was needed.** The version is pinned in `requirements.txt` so nobody upgrades it silently.
* **Known library limitation (from the team's own ACVP notes):** ACVP diagnostics matched 89/90 expected outcomes; the mismatch (ML-DSA-87, tcId 67) uses a 255-byte signing context, which `pqcrypto` 1.0.0 rejects (contexts >253 bytes raise `ValueError`). Phase 2 uses the library's default *empty* context, so it is unaffected, but this is documented in `CRYPTOGRAPHIC_DESIGN.md`. The library is also stated upstream to be un-audited; no FIPS 140 claim is made.

## 3. Existing benchmark methodology (reproduced exactly in Phase 2)

10 warm-up operations, 15 batches x 100 iterations per operation, **median of batch means** (ms), SD across batch means, one key pair reused, 49-byte message (`benchmark.py`). Key/signature sizes from `len()` of the actual objects.

## 4. Existing test status (actually executed in this audit)

Run in a scratch copy (`/tmp`) so originals stayed untouched, Python 3.12.3 / Linux x86-64 / `cryptography` 50.0.2 / `pqcrypto` 1.0.0:

| Check | Result |
|---|---|
| `python -m unittest test_pq_transaction_signature` | **5 tests, all passed** |
| `python pq_simulation_integration.py` | **PASS** for ML-DSA-44/65/87 (original accepted, modified rejected) |
| `python transaction_simulator.py` | 144 scenarios generated |
| `python benchmark.py` | completed; all four algorithms: valid accepted, tampered rejected |
| `test_acvp_vectors.py` | **not executed** - vector files not in the ZIP |
| `solana_rpc_check.py` | **not executed** - needs internet/Solana RPC; irrelevant to Phase 2 |

Reproduced timings (this sandbox: 1 vCPU Xeon 2.1 GHz VM; **different hardware from the team's laptop, so absolute values differ**; sizes and correctness are identical). Median of batch means, ms:

| Algorithm | keygen | sign | verify |
|---|---|---|---|
| Ed25519 | 0.0288 | 0.0272 | 0.0868 |
| ML-DSA-44 | 0.1088 | 5.586 | 0.0965 |
| ML-DSA-65 | 0.1875 | 7.436 | 0.1530 |
| ML-DSA-87 | 0.2704 | 11.425 | 0.2813 |

Files: `results/phase1_reproduction/` (label: *reproduction in the Phase 2 sandbox*). The team's **original** numbers (e.g. ML-DSA-87 signing 16.7464 ms) are in `results/phase1_original_slides/`. The two sets are never merged.

## 5. Strengths, bugs, limitations, technical debt

* Strengths: clean canonical-JSON rule (`json.dumps(sort_keys=True, separators=(",",":"))`), honest scope statements, correct tamper test, reproducible benchmark.
* **Limitation (central to Phase 2):** `transaction_simulator.py` computes parallel time as *serial time / worker count* - arithmetic, not execution. The deck states this explicitly. Phase 2 replaces it with measured execution on separate worker processes. The completed Phase 2 experiments ran on localhost; physical multi-laptop validation remains pending.
* No concurrency, no network, no persistence, no fault handling.
* Flat directory with no package structure; scripts write outputs next to the sources (risk of overwriting results). Benchmark reuses one key pair and one message.
* No functional bug was found in Phase 1 code.

## 6. Reuse / modify / new

| Phase 1 element | Phase 2 treatment |
|---|---|
| Ed25519 + ML-DSA calls | **Reused** inside `dpqc/crypto/*_provider.py` (same libraries, same API) |
| Canonical JSON rule | **Reused** (`dpqc/distributed/serialization.canonical_json`), asserted byte-identical in tests |
| Tamper test (amount change after signing) | **Reused** as the "message" tamper mode of the workload generator |
| Benchmark methodology | **Reused** in `dpqc/benchmark/crypto_microbench.py` (writes new files) |
| Transaction simulator | **Preserved untouched**; superseded for scaling claims by measured runs |
| Phase 1 files and results | **Preserved** in `phase1/` and `results/phase1_*` |
| Worker/coordinator/protocol/scheduler/fault tolerance/storage/dashboard/deployment scripts | **New** |

