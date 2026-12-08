import pandas as pd
import streamlit as st

from dpqc.dashboard.components.common import experiments_df, need, sidebar_connect

st.title("Fault tolerance")
client = sidebar_connect()
if need(client):
    df = experiments_df(client)
    if df.empty:
        st.info("No experiments yet.")
    else:
        f = df[(df.worker_failures > 0) | (df.reassigned > 0) | (df.failed_jobs > 0) | df.fault.notna()]
        if f.empty:
            st.info("No experiment with injected or observed failures yet. Run one with a fault (Run experiment page).")
        else:
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Worker failures detected", int(f.worker_failures.sum()))
            c2.metric("Jobs reassigned", int(f.reassigned.sum()))
            c3.metric("Retry attempts", int(f.retries.sum()))
            c4.metric("Recovered / permanently failed", f"{int(f.recovered.sum())} / {int(f.failed_jobs.sum())}")
            st.dataframe(f[["experiment_id", "algorithm", "workers", "n", "worker_failures", "reassigned", "retries", "recovered",
                            "failed_jobs", "recovery_time_s", "mismatches", "deployment"]])
            eid = st.selectbox("Failure/recovery event timeline", list(f.experiment_id))
            ev = pd.DataFrame(client.get(f"/api/v1/experiments/{eid}/results")["failure_events"])
            if not ev.empty:
                ev["time"] = pd.to_datetime(ev["ts"], unit="s")
                st.dataframe(ev.drop(columns=["id", "experiment_id", "ts"]))
