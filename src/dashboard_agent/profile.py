"""Column profiling. The profile (names, kinds, simple stats, a few category values) is all a model ever sees. Never raw rows."""

import re

import pandas as pd
from pydantic import BaseModel

MEASURE_WORDS = ("revenue", "sales", "amount", "profit", "income", "cost", "price", "total", "spend", "value", "units", "quantity", "qty", "margin", "balance", "volume", "count")
RATE_WORDS = ("discount", "rate", "pct", "percent", "ratio", "score", "rating", "margin", "price")
ID_WORDS = ("id", "uuid", "guid", "key", "code", "sku", "number", "no")


class Column(BaseModel):
    name: str
    kind: str  # numeric | date | category | id | text
    missing: int = 0
    unique: int = 0
    min: float | str | None = None
    max: float | str | None = None
    mean: float | None = None
    total: float | None = None
    values: list[str] = []  # all distinct values, for category columns only (<= 50)
    counts: list[int] = []


class Profile(BaseModel):
    rows: int
    columns: list[Column]

    def col(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)

    def of(self, *kinds: str) -> list[Column]:
        return [c for c in self.columns if c.kind in kinds]


def tokens(name: str) -> list[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    return [t for t in re.split(r"[^A-Za-z0-9]+", s.lower()) if t]


FREE_TEXT_WORDS = ("note", "notes", "comment", "comments", "remark", "remarks", "feedback", "message", "email", "phone", "address", "ssn", "description", "review")
PERSON_WORDS = ("customer", "employee", "patient", "person", "first", "last", "full", "user", "contact", "client", "member")


def is_private(name: str) -> bool:
    """Columns whose values are likely free text or personal. Their values are never offered as chart categories or sent to a model."""
    t = tokens(name)
    return any(w in FREE_TEXT_WORDS for w in t) or ("name" in t and any(w in PERSON_WORDS for w in t))


def classify(s: pd.Series, name: str) -> str:
    nn = s.dropna()
    toks = tokens(name)
    if pd.api.types.is_datetime64_any_dtype(s):
        return "date"
    n = len(nn)
    uniq = nn.nunique()
    if pd.api.types.is_numeric_dtype(s):
        is_idlike = toks and toks[-1] in ("id", "key", "uuid") and uniq > 0.5 * max(n, 1)
        is_year = (toks[-1:] == ["year"]) and uniq < 40
        if is_idlike:
            return "id"
        if is_year or (uniq <= 12 and n > 60 and nn.round().eq(nn).all() and not any(w in toks for w in MEASURE_WORDS + RATE_WORDS)):
            return "category"
        return "numeric"
    if n == 0 or is_private(name):
        return "text"
    avg_len = nn.astype(str).str.len().mean()
    if toks and toks[-1] in ID_WORDS and uniq > 0.3 * n:
        return "id"
    if uniq <= 50 and uniq <= max(2, 0.5 * n) and avg_len < 40:
        return "category"
    if uniq > 0.9 * n and avg_len < 24:
        return "id"
    return "text"


def build(df: pd.DataFrame) -> Profile:
    cols = []
    for name in df.columns:
        s = df[name]
        kind = classify(s, name)
        nn = s.dropna()
        c = Column(name=name, kind=kind, missing=int(s.isna().sum()), unique=int(nn.nunique()))
        if kind == "numeric" and len(nn):
            c.min, c.max, c.mean, c.total = float(nn.min()), float(nn.max()), float(nn.mean()), float(nn.sum())
        elif kind == "date" and len(nn):
            c.min, c.max = nn.min().date().isoformat(), nn.max().date().isoformat()
        elif kind == "category":
            vc = nn.astype(str).value_counts()
            c.values, c.counts = list(vc.index), [int(x) for x in vc.values]
        cols.append(c)
    return Profile(rows=len(df), columns=cols)


def llm_payload(p: Profile) -> dict:
    """What a model is allowed to see: structure and aggregates only. No rows, no ids, no free text. Category values only when there are few of them."""
    out = []
    for c in p.columns:
        d = {"name": c.name, "kind": c.kind, "missing": c.missing, "unique": c.unique}
        if c.kind in ("numeric", "date"):
            d.update(min=c.min, max=c.max)
        if c.kind == "category" and c.unique <= 20:
            d["values"] = c.values
        out.append(d)
    return {"rows": p.rows, "columns": out}


def is_rate(name: str) -> bool:
    return any(w in tokens(name) for w in RATE_WORDS)


def measure_rank(c: Column) -> float:
    t = tokens(c.name)
    r = 0.0
    if any(w in t for w in MEASURE_WORDS):
        r += 2
    if is_rate(c.name):
        r -= 1
    if c.name.lower() in ("revenue", "sales", "profit"):
        r += 1
    return r
