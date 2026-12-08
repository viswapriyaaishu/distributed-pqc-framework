import time

import streamlit as st

from dpqc.dashboard.components.common import need, sidebar_connect
from dpqc.crypto import ALGORITHMS

st.title("Run an experiment")
client = sidebar_connect()
if need(client):
    active = [w["worker_id"] for w in client.workers() if w["status"] == "ACTIVE"]
    st.write(f"Active workers: {active or 'none'}")
    with st.form("run"):
        kind = st.selectbox("Kind", ["distributed", "baseline"])
        alg = st.selectbox("Algorithm", ALGORITHMS)
        n = st.number_input("Transactions", 10, 200000, 1000, step=100)
        inv = st.selectbox("Invalid-signature %", [0, 1, 5, 10])
        nw = st.number_input("Workers", 1, max(len(active), 1), max(len(active), 1))
        pol = st.selectbox("Scheduling policy", client.get("/api/v1/config")["scheduling_policies"], index=2)
        bs = st.number_input("Batch size", 1, 1000, 10)
        go = st.form_submit_button("Start")
    if go:
        eid = client.submit({"name": "dashboard", "kind": kind, "algorithm": alg, "n_transactions": int(n), "invalid_pct": float(inv),
                             "num_workers": int(nw) if kind == "distributed" else None, "scheduling_policy": pol, "batch_size": int(bs)})
        bar, box = st.progress(0.0), st.empty()
        while True:
            e = client.get(f"/api/v1/experiments/{eid}")
            p = e.get("progress", {})
            counts = p.get("counts", {})
            done = counts.get("COMPLETED", 0) + counts.get("FAILED", 0)
            bar.progress(min(done / max(int(n), 1), 1.0))
            box.write(f"{e['status']} - {p.get('phase', '')} - {counts}")
            if e["status"] in ("COMPLETED", "FAILED"):
                break
            time.sleep(0.5)
        if e["status"] == "COMPLETED":
            s = e["summary"]
            st.success(f"{s['verified']} verified, {s['accepted']} accepted, {s['rejected']} rejected, {s['failed_jobs']} failed; "
                       f"{s['throughput_tps']:.0f} tx/s in {s['duration_s']:.3f}s; mismatches={s['verdict_mismatches']}")
            for table in ("summary", "jobs", "batches"):
                r = client.http.get(f"/api/v1/experiments/{eid}/export", params={"table": table, "format": "csv"})
                st.download_button(f"Download {table}.csv", r.text, file_name=f"{eid}_{table}.csv")
        else:
            st.error(e.get("error"))
