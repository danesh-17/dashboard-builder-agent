"""All numbers come from here: plain pandas, no model involved."""

import math

import pandas as pd

from dashboard_agent.spec import Filter, NewVisual

FREQ = {"day": "D", "week": "W-MON", "month": "MS", "quarter": "QS", "year": "YS"}


def apply_filters(df: pd.DataFrame, filters: list[Filter]) -> pd.DataFrame:
    for f in filters:
        if f.column in df.columns:
            df = df[df[f.column].astype(str).isin(f.values)]
    return df


def _num(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _agg(s: pd.Series, how: str):
    if how == "count":
        return float(s.count())
    if how == "nunique":
        return float(s.nunique())
    return _num(getattr(s, how)()) if pd.api.types.is_numeric_dtype(s) else None


def _agg_group(g, measure: str | None, how: str) -> pd.Series:
    if measure is None:
        return g.size().astype(float)
    if how == "count":
        return g[measure].count().astype(float)
    if how == "nunique":
        return g[measure].nunique().astype(float)
    return getattr(g[measure], how)()


def compute(df: pd.DataFrame, s: NewVisual) -> dict:
    n = len(df)
    if n == 0:
        return {"empty": True}
    if s.kind == "kpi":
        if s.measure is None:
            return {"value": float(n)}
        col = df[s.measure]
        if pd.api.types.is_datetime64_any_dtype(col):
            v = getattr(col, s.agg)()
            return {"text": v.date().isoformat() if pd.notna(v) else None}
        return {"value": _agg(col, s.agg)}
    if s.kind in ("bar", "pie"):
        g = df.dropna(subset=[s.dimension]).groupby(s.dimension, observed=True)
        r = _agg_group(g, s.measure, s.agg).dropna().sort_values(ascending=s.sort == "asc")
        extra = None
        if len(r) > s.top_n:
            if s.kind == "pie" and s.agg in ("sum", "count"):
                extra = float(r.iloc[s.top_n:].sum())
            r = r.iloc[: s.top_n]
        labels, values = [str(i) for i in r.index], [float(x) for x in r.values]
        if extra:
            labels.append("Other")
            values.append(extra)
        return {"labels": labels, "values": values}
    if s.kind == "line":
        d = df.dropna(subset=[s.time]).set_index(s.time).sort_index()
        g = d.resample(FREQ[s.grain])
        if s.measure is None:
            r = g.size().astype(float)
        elif s.agg == "count":
            r = g[s.measure].count().astype(float)
        elif s.agg == "nunique":
            r = g[s.measure].nunique().astype(float)
        else:
            r = getattr(g[s.measure], s.agg)()
        r = r.iloc[-120:]
        return {"labels": [i.date().isoformat() for i in r.index], "values": [(_num(x) if _num(x) is not None else 0.0) for x in r.values]}
    if s.kind == "scatter":
        d = df[[s.x, s.y]].dropna()
        if len(d) > 500:
            d = d.sample(500, random_state=1)
        return {"points": [[float(a), float(b)] for a, b in zip(d[s.x], d[s.y], strict=True)]}
    if s.kind == "histogram":
        col = df[s.measure].dropna()
        if col.empty:
            return {"empty": True}
        cuts = pd.cut(col, bins=12)
        vc = cuts.value_counts(sort=False)
        return {"edges": [float(i.left) for i in vc.index] + [float(vc.index[-1].right)], "counts": [int(x) for x in vc.values]}
    head = df[s.columns].head(20)
    rows = [["" if pd.isna(v) else (v.date().isoformat() if hasattr(v, "date") and not isinstance(v, str) else (f"{v:,.2f}" if isinstance(v, float) else str(v))) for v in r]
            for r in head.itertuples(index=False)]
    return {"columns": s.columns, "rows": rows}
