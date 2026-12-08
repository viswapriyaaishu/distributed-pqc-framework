"""Shared dashboard helpers. All data comes from the coordinator REST API."""
from __future__ import annotations

import os

import pandas as pd
import streamlit as st

from dpqc.client.workload_submitter import CoordinatorClient


def sidebar_connect():
    """Sidebar connection form. Returns a CoordinatorClient or None."""
    st.sidebar.header("Coordinator")
    url = st.sidebar.text_input("Coordinator URL", st.session_state.get("url", os.environ.get("DPQC_COORDINATOR_URL", "http://127.0.0.1:8000")))
    token = st.sidebar.text_input("Auth token", st.session_state.get("token", os.environ.get("DPQC_AUTH_TOKEN", "")), type="password")
    st.session_state["url"], st.session_state["token"] = url, token
    if not token:
        st.sidebar.warning("Enter the shared auth token.")
        return None
    try:
        c = CoordinatorClient(url, token, timeout=10)
        c.get("/api/v1/overview")
        st.sidebar.success("Connected")
        return c
    except Exception as exc:  # noqa: BLE001
        st.sidebar.error(f"Cannot reach coordinator: {type(exc).__name__}")
        return None


def experiments_df(client) -> pd.DataFrame:
    rows = []
    for e in client.get("/api/v1/experiments?limit=5000")["experiments"]:
        s, c = e.get("summary"), e.get("config", {})
        if e["status"] != "COMPLETED" or not s:
            continue
        net = s.get("network") or {}
        ft = s.get("fault_tolerance") or {}
        rows.append({
            "experiment_id": e["experiment_id"], "name": c.get("name"), "kind": e["kind"], "algorithm": s["algorithm"],
            "workers": s["num_workers"], "policy": s.get("scheduling_policy") or "-", "n": c.get("n_transactions"),
            "batch_size": c.get("batch_size"), "duration_s": s["duration_s"], "throughput_tps": s["throughput_tps"],
            "speedup": s.get("speedup"), "efficiency": s.get("parallel_efficiency"), "verified": s["verified"],
            "accepted": s["accepted"], "rejected": s["rejected"], "failed_jobs": s["failed_jobs"],
            "mismatches": s["verdict_mismatches"], "crypto_median_ms": s["crypto_latency_ms"]["median"],
            "crypto_p95_ms": s["crypto_latency_ms"]["p95"], "crypto_p99_ms": s["crypto_latency_ms"]["p99"],
            "e2e_median_ms": s["service_latency_ms"]["median"], "e2e_p95_ms": s["service_latency_ms"]["p95"],
            "request_bytes": net.get("request_bytes_total"), "response_bytes": net.get("response_bytes_total"),
            "total_bytes": net.get("total_bytes"), "avg_rtt_ms": net.get("avg_rtt_ms"),
            "net_overhead_ms_per_tx": net.get("network_overhead_ms_per_tx"),
            "reassigned": ft.get("jobs_requiring_reassignment", 0), "recovered": ft.get("jobs_recovered", 0),
            "retries": ft.get("retry_attempts", 0), "worker_failures": ft.get("worker_failures_detected", 0),
            "recovery_time_s": ft.get("recovery_time_s"), "deployment": (e.get("environment") or {}).get("deployment_classification", ""),
            "per_worker": s.get("per_worker", []), "fault": c.get("fault"), "created_at": e["created_at"]})
    return pd.DataFrame(rows)


def deployment_banner(df: pd.DataFrame) -> None:
    if df.empty:
        return
    if df["deployment"].str.startswith("localhost_multi_process").any():
        st.warning("Some displayed experiments ran with all workers on the coordinator's machine "
                   "(localhost multi-process). They validate the protocol, **not** multi-laptop performance.")


def need(client) -> bool:
    if client is None:
        st.info("Connect to a running coordinator using the sidebar.")
        return False
    return True
