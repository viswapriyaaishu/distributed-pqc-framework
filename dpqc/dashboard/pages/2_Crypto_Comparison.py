import pandas as pd
import plotly.express as px
import streamlit as st

from dpqc.dashboard.components import charts
from dpqc.dashboard.components.common import experiments_df, need, sidebar_connect

st.title("Cryptographic comparison: Classical and post-quantum algorithms")
client = sidebar_connect()
if need(client):
    local = client.get("/api/v1/benchmarks/local")
    micro = {k: v for k, v in local.items() if "microbench_" in k or "benchmark_results" in k}
    if not micro:
        st.info("No local microbenchmark CSV found on the coordinator. Run `python -m dpqc.benchmark.crypto_microbench`.")
    else:
        name = st.selectbox("Local microbenchmark file (Phase 1 reproduction or Phase 2 re-run)", sorted(micro))
        rows = pd.DataFrame(micro[name])
        if "keygen_median_batch_mean_ms" in rows:
            m = rows.rename(columns={"keygen_median_batch_mean_ms": "keygen_ms", "sign_median_batch_mean_ms": "sign_ms",
                                     "verify_median_batch_mean_ms": "verify_ms"})
        else:   # Phase 1 CSV format - discover columns generically
            m = rows.copy()
        st.caption("Local, single-machine cryptographic timings (no network). Median of batch means.")
        cols = [c for c in ("keygen_ms", "sign_ms", "verify_ms", "signature_bytes") if c in m]
        for c in cols:
            m[c] = pd.to_numeric(m[c])
        grid = st.columns(2)
        for i, c in enumerate(cols):
            grid[i % 2].plotly_chart(charts.bar(m, "algorithm", c, {"keygen_ms": "Key generation latency (ms)", "sign_ms": "Signing latency (ms)",
                                     "verify_ms": "Verification latency (ms)", "signature_bytes": "Signature size (bytes)"}[c]))
    df = experiments_df(client)
    if not df.empty:
        st.subheader("End-to-end (distributed, includes network + queueing) vs crypto-only")
        d = df[df.kind == "distributed"]
        if not d.empty:
            g = d.groupby("algorithm", as_index=False)[["crypto_median_ms", "e2e_median_ms", "throughput_tps"]].median()
            l = g.melt(id_vars="algorithm", value_vars=["crypto_median_ms", "e2e_median_ms"], var_name="latency", value_name="ms")
            st.plotly_chart(px.bar(l, x="algorithm", y="ms", color="latency", barmode="group", log_y=True,
                                   title="Crypto-only vs end-to-end job latency (median, log scale)",
                                   category_orders={"algorithm": charts.ALG_ORDER}))
            st.plotly_chart(charts.bar(g, "algorithm", "throughput_tps", "Distributed throughput (tx/s, median across stored runs)"))
