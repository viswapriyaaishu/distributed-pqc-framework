**Coordinator machine:** vm | Linux-6.18.44-fc-v1362-x86_64-with-glibc2.39 | Intel(R) Xeon(R) Processor @ 2.10GHz | logical CPUs 1 | RAM 3991 MB | Python 3.12.3 | libs {'cryptography': '50.0.2', 'pqcrypto': '1.0.0', 'fastapi': '0.165.2', 'uvicorn': '0.55.0', 'httpx': '0.29.0', 'pydantic': '2.14.4'}

**Deployment classification(s):** local_only; localhost_multi_process (workers share the coordinator's machine - NOT a multi-machine measurement)

**Completed experiments in database:** 88 (baseline 12, distributed 76)

### Experiment medians (A baseline, C worker counts, G policies, F fault)
| algorithm | experiment | workers | policy | runs | duration s (median) | duration s (sd) | throughput tx/s (median) | speedup (median) | efficiency (median) | verdict mismatches | failed jobs |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Ed25519 | A-baseline | 0 | - | 3 | 0.1194 | 0.03284 | 8378 |  |  | 0 | 0 |
| Ed25519 | C-workers-1 | 1 | least_outstanding | 3 | 0.5853 | 0.03301 | 1709 | 0.2132 | 0.2132 | 0 | 0 |
| Ed25519 | C-workers-2 | 2 | least_outstanding | 3 | 0.5561 | 0.04393 | 1798 | 0.2359 | 0.1179 | 0 | 0 |
| Ed25519 | C-workers-3 | 3 | least_outstanding | 3 | 0.5287 | 0.04615 | 1892 | 0.2306 | 0.07687 | 0 | 0 |
| Ed25519 | F-fault-partition | 3 | least_outstanding | 1 | 0.6628 |  | 1509 | 0.1703 | 0.05677 | 0 | 0 |
| Ed25519 | G-policy-least_outstanding | 3 | least_outstanding | 3 | 0.5654 | 0.04371 | 1769 | 0.2111 | 0.07037 | 0 | 0 |
| Ed25519 | G-policy-random | 3 | random | 3 | 0.622 | 0.06604 | 1608 | 0.2045 | 0.06817 | 0 | 0 |
| Ed25519 | G-policy-round_robin | 3 | round_robin | 3 | 0.5665 | 0.0478 | 1765 | 0.1992 | 0.06641 | 0 | 0 |
| ML-DSA-44 | A-baseline | 0 | - | 3 | 0.1373 | 0.01602 | 7282 |  |  | 0 | 0 |
| ML-DSA-44 | C-workers-1 | 1 | least_outstanding | 3 | 0.5812 | 0.07327 | 1721 | 0.2515 | 0.2515 | 0 | 0 |
| ML-DSA-44 | C-workers-2 | 2 | least_outstanding | 3 | 0.6954 | 0.06721 | 1438 | 0.1975 | 0.09874 | 0 | 0 |
| ML-DSA-44 | C-workers-3 | 3 | least_outstanding | 3 | 0.5899 | 0.02137 | 1695 | 0.2352 | 0.07841 | 0 | 0 |
| ML-DSA-44 | F-fault-partition | 3 | least_outstanding | 1 | 0.7059 |  | 1417 | 0.1945 | 0.06485 | 0 | 0 |
| ML-DSA-44 | G-policy-least_outstanding | 3 | least_outstanding | 3 | 0.6591 | 0.06695 | 1517 | 0.2152 | 0.07173 | 0 | 0 |
| ML-DSA-44 | G-policy-random | 3 | random | 3 | 0.7617 | 0.103 | 1313 | 0.1738 | 0.05793 | 0 | 0 |
| ML-DSA-44 | G-policy-round_robin | 3 | round_robin | 3 | 0.7056 | 0.2191 | 1417 | 0.23 | 0.07666 | 0 | 0 |
| ML-DSA-65 | A-baseline | 0 | - | 3 | 0.21 | 0.04983 | 4762 |  |  | 0 | 0 |
| ML-DSA-65 | C-workers-1 | 1 | least_outstanding | 3 | 0.6672 | 0.06382 | 1499 | 0.3147 | 0.3147 | 0 | 0 |
| ML-DSA-65 | C-workers-2 | 2 | least_outstanding | 3 | 0.7607 | 0.162 | 1315 | 0.2761 | 0.138 | 0 | 0 |
| ML-DSA-65 | C-workers-3 | 3 | least_outstanding | 3 | 0.8647 | 0.06516 | 1156 | 0.2428 | 0.08095 | 0 | 0 |
| ML-DSA-65 | F-fault-partition | 3 | least_outstanding | 1 | 1.113 |  | 898.3 | 0.1886 | 0.06288 | 0 | 0 |
| ML-DSA-65 | G-policy-least_outstanding | 3 | least_outstanding | 3 | 0.87 | 0.07668 | 1149 | 0.2687 | 0.08958 | 0 | 0 |
| ML-DSA-65 | G-policy-random | 3 | random | 3 | 0.7028 | 0.1745 | 1423 | 0.2933 | 0.09777 | 0 | 0 |
| ML-DSA-65 | G-policy-round_robin | 3 | round_robin | 3 | 0.8255 | 0.07889 | 1211 | 0.2845 | 0.09483 | 0 | 0 |
| ML-DSA-87 | A-baseline | 0 | - | 3 | 0.4095 | 0.1187 | 2442 |  |  | 0 | 0 |
| ML-DSA-87 | C-workers-1 | 1 | least_outstanding | 3 | 0.8186 | 0.1858 | 1222 | 0.4997 | 0.4997 | 0 | 0 |
| ML-DSA-87 | C-workers-2 | 2 | least_outstanding | 3 | 0.9406 | 0.1632 | 1063 | 0.4354 | 0.2177 | 0 | 0 |
| ML-DSA-87 | C-workers-3 | 3 | least_outstanding | 3 | 1.067 | 0.06453 | 937 | 0.3697 | 0.1232 | 0 | 0 |
| ML-DSA-87 | F-fault-partition | 3 | least_outstanding | 1 | 0.9821 |  | 1018 | 0.5774 | 0.1925 | 0 | 0 |
| ML-DSA-87 | G-policy-least_outstanding | 3 | least_outstanding | 3 | 1.268 | 0.2274 | 788.8 | 0.3166 | 0.1055 | 0 | 0 |
| ML-DSA-87 | G-policy-random | 3 | random | 3 | 1.096 | 0.2201 | 912.4 | 0.4798 | 0.1599 | 0 | 0 |
| ML-DSA-87 | G-policy-round_robin | 3 | round_robin | 3 | 1.107 | 0.1951 | 903.4 | 0.4693 | 0.1564 | 0 | 0 |

### Latency separation and network cost (3 worker processes, batch size 10)
| algorithm | crypto-only median ms | crypto p95 | crypto p99 | end-to-end (batch RTT) median ms | e2e p95 ms | request B/tx | response B/tx | total MB | network overhead ms/tx | baseline decode+verify median ms |
|---|---|---|---|---|---|---|---|---|---|---|
| Ed25519 | 0.1112 | 0.1853 | 2.385 | 28.14 | 38.74 | 736.9 | 194.6 | 0.9315 | 2.333 | 0.1111 |
| ML-DSA-44 | 0.1168 | 0.176 | 2.33 | 29.36 | 40.99 | 5591 | 196.6 | 5.788 | 2.554 | 0.128 |
| ML-DSA-65 | 0.2449 | 0.4149 | 6.066 | 42.71 | 64.93 | 7627 | 196.7 | 7.824 | 3.626 | 0.2006 |
| ML-DSA-87 | 0.5022 | 8.383 | 13.41 | 55.49 | 87.69 | 1.024e+04 | 197 | 10.44 | 3.74 | 0.323 |

### Fault tolerance (worker partitioned after 25% of jobs complete)
| algorithm | fault | worker failures detected | failed batches | jobs reassigned | jobs recovered | jobs permanently failed | retry attempts | recovery time s | verdict mismatches |
|---|---|---|---|---|---|---|---|---|---|
| ML-DSA-87 | partition | 1 | 3 | 30 | 30 | 0 | 30 | 0.08391 | 0 |
| ML-DSA-65 | partition | 1 | 3 | 30 | 30 | 0 | 30 | 0.08778 | 0 |
| ML-DSA-44 | partition | 1 | 3 | 30 | 30 | 0 | 30 | 0.08553 | 0 |
| Ed25519 | partition | 1 | 3 | 30 | 30 | 0 | 30 | 0.04914 | 0 |

### Worker utilisation (one ML-DSA-65, 3-worker run)
| experiment | worker | jobs | crypto utilisation | avg verify ms | avg RTT ms |
|---|---|---|---|---|---|
| exp-20261208-060353-57c385 | local-w1 | 360 | 0.1774 | 0.4262 | 41.61 |
| exp-20261208-060353-57c385 | local-w2 | 330 | 0.1499 | 0.3928 | 44.69 |
| exp-20261208-060353-57c385 | local-w3 | 310 | 0.152 | 0.424 | 48.81 |

### Local microbenchmark (microbench_vm_20261208T055822Z.csv; 15 x 100, 10 warm-up; median of batch means)
| algorithm | keygen ms | sign ms | verify ms | verify SD ms | pk B | sk B | sig B |
|---|---|---|---|---|---|---|---|
| Ed25519 | 0.03951 | 0.06597 | 0.1081 | 0.01542 | 32 | 32 | 64 |
| ML-DSA-44 | 0.1331 | 6.61 | 0.1169 | 0.001321 | 1312 | 2560 | 2420 |
| ML-DSA-65 | 0.23 | 9.649 | 0.1881 | 0.004638 | 1952 | 4032 | 3309 |
| ML-DSA-87 | 0.3301 | 13.61 | 0.2926 | 0.004746 | 2592 | 4896 | 4627 |
