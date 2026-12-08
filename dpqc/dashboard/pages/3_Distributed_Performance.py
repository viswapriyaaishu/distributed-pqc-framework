import pandas as pd
import streamlit as st

from dpqc.dashboard.components import charts
from dpqc.dashboard.components.common import deployment_banner, experiments_df, need, sidebar_connect

st.title("Distributed performance")
client = sidebar_connect()
if need(client):
    df = experiments_df(client)
    deployment_banner(df)
    d = df[df.kind == "distributed"] if not df.empty else df
    if d.empty:
        st.info("No completed distributed experiments yet.")
    else:
        algs = st.multiselect("Algorithms", charts.ALG_ORDER, default=[a for a in charts.ALG_ORDER if a in set(d.algorithm)])
        d = d[d.algorithm.isin(algs)]
        scaling = d[d.name.str.startswith("C-workers") | (d.policy == d.policy.mode().iloc[0])] if not d.empty else d
        st.caption("Values are medians across stored runs with the same algorithm and worker count. Baseline = sequential run of the same workload on the coordinator.")
        c1, c2 = st.columns(2)
        c1.plotly_chart(charts.line_by_workers(scaling, "throughput_tps", "Throughput vs worker count (tx/s)"))
        c2.plotly_chart(charts.line_by_workers(scaling, "e2e_median_ms", "End-to-end latency vs worker count (ms, median)"))
        s = scaling.dropna(subset=["speedup"])
        c3, c4 = st.columns(2)
        c3.plotly_chart(charts.line_by_workers(s, "speedup", "Speedup vs worker count (baseline / distributed)") if not s.empty else charts.empty("no matching baseline"))
        c4.plotly_chart(charts.line_by_workers(s, "efficiency", "Parallel efficiency (speedup / workers)") if not s.empty else charts.empty("no matching baseline"))
        st.subheader("Scheduling policy comparison")
        pol = d[d.name.str.startswith("G-policy")]
        if pol.empty:
            st.info("Run the suite with --policies to populate this chart.")
        else:
            g = pol.groupby(["algorithm", "policy"], as_index=False)[["duration_s", "throughput_tps"]].median()
            st.plotly_chart(charts.bar(g, "policy", "throughput_tps", "Throughput by scheduling policy", color="algorithm"))
        st.subheader("Worker utilization (pick an experiment)")
        eid = st.selectbox("Experiment", list(d.sort_values("created_at", ascending=False).experiment_id))
        row = d[d.experiment_id == eid].iloc[0]
        st.plotly_chart(charts.utilization_chart(row.per_worker, f"Worker crypto utilization - {eid}"))
        st.dataframe(pd.DataFrame(row.per_worker))
