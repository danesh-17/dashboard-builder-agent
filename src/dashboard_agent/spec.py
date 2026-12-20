"""Visual specifications. A spec is a small, validated description of WHAT to show. Numbers are always computed in code (compute.py),
so a model that proposes specs can be wrong about taste but never about arithmetic, and it can never reference a column that does not exist."""

import re
from typing import Literal

from pydantic import BaseModel

from dashboard_agent.profile import Profile

Kind = Literal["kpi", "bar", "line", "pie", "scatter", "histogram", "table"]
Agg = Literal["sum", "mean", "median", "min", "max", "count", "nunique"]
Grain = Literal["day", "week", "month", "quarter", "year"]
MAX_VISUALS = 24
MAX_TOP = 50
MAX_TABLE_COLS = 12
AGG_WORD = {"sum": "Total", "mean": "Average", "median": "Median", "min": "Lowest", "max": "Highest", "count": "Count of", "nunique": "Distinct"}


class NewVisual(BaseModel):
    """What a planner (reference or Claude) proposes."""
    kind: Kind
    title: str = ""
    measure: str | None = None
    agg: Agg = "sum"
    dimension: str | None = None
    time: str | None = None
    grain: Grain = "month"
    x: str | None = None
    y: str | None = None
    top_n: int = 10
    sort: Literal["desc", "asc"] = "desc"
    columns: list[str] = []


class VisualSpec(NewVisual):
    id: str = ""
    status: Literal["pending", "kept", "removed"] = "pending"


class Filter(BaseModel):
    column: str
    values: list[str]


def signature(s: NewVisual) -> tuple:
    return (s.kind, s.measure, s.agg, s.dimension, s.time, s.grain if s.kind == "line" else None, s.x, s.y, tuple(s.columns))


def _label(column: str | None) -> str:
    return column or "rows"


def auto_title(s: NewVisual) -> str:
    if s.kind == "kpi":
        return f"{AGG_WORD[s.agg]} {_label(s.measure)}" if s.measure else "Number of rows"
    if s.kind in ("bar", "pie"):
        base = f"{AGG_WORD[s.agg]} {_label(s.measure)}" if s.measure else "Number of rows"
        return f"{base} by {s.dimension}"
    if s.kind == "line":
        base = f"{AGG_WORD[s.agg]} {_label(s.measure)}" if s.measure else "Number of rows"
        return f"{base} per {s.grain}"
    if s.kind == "scatter":
        return f"{s.y} vs {s.x}"
    if s.kind == "histogram":
        return f"Distribution of {s.measure}"
    return "Data preview"


def clean_title(title: str, s: NewVisual, prof: Profile) -> str:
    """Model-written titles are kept only when plain: no markup, no invented numbers."""
    t = re.sub(r"[\x00-\x1f<>]", "", (title or "").strip())[:80]
    allowed_digits = " ".join(c.name for c in prof.columns)
    if not t or any(ch.isdigit() for ch in t) and not set(re.findall(r"\d+", t)) <= set(re.findall(r"\d+", allowed_digits)):
        return auto_title(s)
    return t


def validate(s: NewVisual, prof: Profile) -> list[str]:
    """Reasons the spec cannot be drawn. Empty list means it is valid."""
    errs: list[str] = []

    def col(name, *kinds, what):
        c = prof.col(name) if name else None
        if c is None:
            errs.append(f"{what} '{name}' is not a column in this file")
            return None
        if kinds and c.kind not in kinds:
            errs.append(f"'{name}' is a {c.kind} column and cannot be used as {what}")
            return None
        return c

    def measure():
        if s.agg in ("count",) and not s.measure:
            return
        if s.agg == "count" or s.agg == "nunique":
            col(s.measure, what="measure")
        elif s.agg in ("min", "max"):
            col(s.measure, "numeric", "date", what="measure")
        else:
            col(s.measure, "numeric", what="measure")

    if s.kind == "kpi":
        measure()
    elif s.kind in ("bar", "pie"):
        col(s.dimension, "category", what="dimension")
        measure()
    elif s.kind == "line":
        col(s.time, "date", what="time column")
        measure()
    elif s.kind == "scatter":
        col(s.x, "numeric", what="x column")
        col(s.y, "numeric", what="y column")
        if s.x and s.x == s.y:
            errs.append("x and y must be different columns")
    elif s.kind == "histogram":
        col(s.measure, "numeric", what="measure")
    elif s.kind == "table":
        if not s.columns:
            return errs
        for c in s.columns[:MAX_TABLE_COLS]:
            if prof.col(c) is None:
                errs.append(f"column '{c}' is not in this file")
    return errs


def normalize(s: NewVisual, prof: Profile) -> NewVisual:
    """Clamp harmless out-of-range values (top_n) and clean the title. Call after validate()."""
    s = s.model_copy(deep=True)
    s.top_n = max(1, min(int(s.top_n or 10), MAX_TOP))
    s.columns = [c for c in s.columns if prof.col(c)][:MAX_TABLE_COLS]
    if s.kind == "table" and not s.columns:
        s.columns = [c.name for c in prof.columns if c.kind != "text"][:8]
    s.title = clean_title(s.title, s, prof)
    return s


def explain(s: NewVisual, rows: int, total: int) -> str:
    """Plain-language description of exactly how the numbers were computed. This is the opposite of a black box."""
    scope = f"{rows:,} of {total:,} rows" if rows != total else f"all {total:,} rows"
    a = {"sum": "adds up", "mean": "averages", "median": "takes the median of", "min": "finds the lowest", "max": "finds the highest", "count": "counts",
         "nunique": "counts the distinct values of"}[s.agg]
    what = f"{a} {s.measure}" if s.measure else "counts rows"
    if s.kind == "kpi":
        return f"One number: {what} across {scope}."
    if s.kind in ("bar", "pie"):
        return f"{what.capitalize()} for each {s.dimension}, {'largest' if s.sort == 'desc' else 'smallest'} first, showing the top {s.top_n}, from {scope}."
    if s.kind == "line":
        return f"{what.capitalize()} for each {s.grain} of {s.time}, from {scope}."
    if s.kind == "scatter":
        return f"One dot per row: {s.x} across, {s.y} up. Up to 500 rows sampled from {scope}."
    if s.kind == "histogram":
        return f"How many rows fall in each range of {s.measure}, from {scope}."
    return f"The first rows of the table, from {scope}."
