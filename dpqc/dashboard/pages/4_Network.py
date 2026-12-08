import streamlit as st

from dpqc.dashboard.components import charts
from dpqc.dashboard.components.common import deployment_banner, experiments_df, need, sidebar_connect

st.title("Network performance")
client = sidebar_connect()
if need(client):
    df = experiments_df(client)
    deployment_banner(df)
    d = df[df.kind == "distributed"] if not df.empty else df
    if d.empty:
        st.info("No distributed experiments yet.")
    else:
        d = d.assign(request_bytes_per_tx=d.request_bytes / d.n, response_bytes_per_tx=d.response_bytes / d.n)
        g = d.groupby("algorithm", as_index=False)[["request_bytes_per_tx", "response_bytes_per_tx", "total_bytes", "avg_rtt_ms", "net_overhead_ms_per_tx"]].median()
        st.caption("Payload bytes of HTTP bodies only. Network overhead = batch RTT - worker handler time (includes serialization + HTTP stack).")
        c1, c2 = st.columns(2)
        c1.plotly_chart(charts.bar(g, "algorithm", "request_bytes_per_tx", "Request bytes per transaction"))
        c2.plotly_chart(charts.bar(g, "algorithm", "response_bytes_per_tx", "Response bytes per transaction"))
        c3, c4 = st.columns(2)
        c3.plotly_chart(charts.bar(g, "algorithm", "total_bytes", "Total transmitted bytes (per experiment)"))
        c4.plotly_chart(charts.bar(g, "algorithm", "net_overhead_ms_per_tx", "Network overhead per transaction (ms)"))
        st.plotly_chart(charts.bar(g, "algorithm", "avg_rtt_ms", "Average batch response time (ms)"))
        st.dataframe(g)
