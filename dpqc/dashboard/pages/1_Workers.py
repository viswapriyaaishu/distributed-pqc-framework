import pandas as pd
import plotly.express as px
import streamlit as st

from dpqc.dashboard.components.common import need, sidebar_connect

st.title("Worker monitoring")
client = sidebar_connect()
if need(client):
    data = client.get("/api/v1/workers")
    ws = data["workers"]
    if not ws:
        st.info("No workers registered yet. Start workers and point them at this coordinator.")
    else:
        df = pd.DataFrame([{"worker_id": w["worker_id"], "ip": w["host"], "port": w["port"], "hostname": w["machine"].get("hostname"),
                            "status": w["status"], "reason": w["unavailable_reason"], "completed": w["completed_jobs"],
                            "pending": w["outstanding_jobs"], "failed": w["failed_jobs"], "avg_verify_ms": w["avg_verify_ms"],
                            "cpu_%": w["cpu_percent"], "mem_%": w["mem_percent"], "mem_rss_MB": w["mem_rss_mb"],
                            "last_heartbeat_age_s": w["last_heartbeat_age_s"], "bytes_tx": w["bytes_tx"], "bytes_rx": w["bytes_rx"]} for w in ws])
        st.dataframe(df)
        col1, col2 = st.columns(2)
        col1.plotly_chart(px.bar(df, x="worker_id", y="cpu_%", title="Worker CPU % (last heartbeat)"))
        col2.plotly_chart(px.bar(df, x="worker_id", y="mem_%", title="Worker memory % (last heartbeat)"))
        st.subheader("Availability events")
        ev = pd.DataFrame(data["events"])
        if not ev.empty:
            ev["time"] = pd.to_datetime(ev["ts"], unit="s")
            st.dataframe(ev.drop(columns=["ts"]).sort_values("time", ascending=False))
        if st.button("Check connectivity (coordinator -> workers)"):
            st.table(pd.DataFrame(client.get("/api/v1/workers/check")["results"]))
    st.button("Refresh")
