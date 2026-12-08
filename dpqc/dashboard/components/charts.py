import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from ...crypto import ALGORITHMS

ALG_ORDER = list(ALGORITHMS)


def _med(df: pd.DataFrame, by: list[str], cols: list[str]) -> pd.DataFrame:
    return df.groupby(by, as_index=False)[cols].median()


def bar(df, x, y, title, color=None, ylabel=None):
    fig = px.bar(df, x=x, y=y, color=color, barmode="group", title=title, category_orders={"algorithm": ALG_ORDER}, text_auto=".4g")
    fig.update_layout(yaxis_title=ylabel or y)
    return fig


def line_by_workers(df, y, title, ylabel=None):
    d = _med(df, ["algorithm", "workers"], [y]).dropna()
    fig = px.line(d, x="workers", y=y, color="algorithm", markers=True, title=title, category_orders={"algorithm": ALG_ORDER})
    fig.update_layout(yaxis_title=ylabel or y, xaxis=dict(dtick=1))
    return fig


def utilization_chart(per_worker_rows: list[dict], title):
    d = pd.DataFrame(per_worker_rows)
    fig = px.bar(d, x="worker_id", y="utilization", title=title, text_auto=".1%")
    fig.update_layout(yaxis_tickformat=".0%", yaxis_title="crypto busy fraction")
    return fig


def empty(msg):
    fig = go.Figure()
    fig.add_annotation(text=msg, showarrow=False)
    return fig
