"""System overview.  Run:  streamlit run dpqc/dashboard/app.py"""
import pandas as pd
import streamlit as st

from dpqc.dashboard.components.common import deployment_banner, experiments_df, need, sidebar_connect

st.set_page_config(page_title="DPQC Dashboard", layout="wide")
st.title("Distributed Post-Quantum Transaction Verification Testbed")
st.caption("Solana-inspired testbed - NOT a modified Solana validator. All numbers below are read live from the coordinator.")
client = sidebar_connect()
if need(client):
    ov = client.get("/api/v1/overview")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Coordinator", ov["coordinator"]["status"].upper(), f"up {ov['coordinator']['uptime_s']:.0f}s")
    c2.metric("Workers connected", ov["workers_active"])
    c3.metric("Workers disconnected", ov["workers_unavailable"])
    c4.metric("Experiments stored", ov["experiments_total"])
    t = ov["totals"]
    c1, c2, c3 = st.columns(3)
    c1.metric("Jobs submitted (all experiments)", f"{t['submitted']:,}")
    c2.metric("Jobs completed (verdict returned)", f"{t['completed']:,}")
    c3.metric("Jobs failed (no verdict)", f"{t['failed']:,}")
    st.subheader("Current experiment")
    if ov["running_experiments"]:
        for p in ov["running_experiments"]:
            st.write(f"**{p['experiment_id']}** - phase {p['phase']} - {p['elapsed_s']}s")
            st.json(p["counts"])
        st.button("Refresh")
    else:
        st.write("No experiment is running.")
    st.subheader("Coordinator machine")
    st.json(ov["coordinator"]["machine"])
    df = experiments_df(client)
    deployment_banner(df)
    if not df.empty:
        st.subheader("Recent experiments")
        st.dataframe(df.drop(columns=["per_worker", "fault"]).sort_values("created_at", ascending=False).head(25))
