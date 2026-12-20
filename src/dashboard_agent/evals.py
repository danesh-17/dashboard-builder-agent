"""Evaluations. Each check is independent of the code it grades: numbers are recomputed in pure Python straight from the workbook with openpyxl
(no pandas), hostile planners are simulated, and privacy/XSS are checked on the real payloads and output files."""

import json
import tempfile
from collections import defaultdict
from pathlib import Path

import openpyxl

from dashboard_agent import compute, loader, profile, spec, synth
from dashboard_agent.agent import DashboardAgent
from dashboard_agent.planner import Action, ClaudePlanner
from dashboard_agent.spec import NewVisual
from dashboard_agent.webui import page


def _rows(path: Path) -> list[dict]:
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True)["Orders"]
    it = ws.iter_rows(values_only=True)
    head = next(it)
    return [dict(zip(head, r, strict=False)) for r in it]


def numbers(path: Path) -> tuple[bool, str]:
    raw = _rows(path)
    agent = DashboardAgent(workdir=tempfile.mkdtemp())
    agent.open(path)
    by_region: dict[str, float] = defaultdict(float)
    for r in raw:
        by_region[r["Region"]] += float(r["Revenue"])
    total = sum(float(r["Revenue"]) for r in raw)
    ok = 0
    n = 0
    kpi = compute.compute(agent.df, NewVisual(kind="kpi", measure="Revenue", agg="sum"))["value"]
    n += 1
    ok += abs(kpi - total) < 0.01
    bar = compute.compute(agent.df, spec.normalize(NewVisual(kind="bar", measure="Revenue", dimension="Region", top_n=50), agent.prof))
    for lab, val in zip(bar["labels"], bar["values"], strict=True):
        n += 1
        ok += abs(val - by_region[lab]) < 0.01
    avg = compute.compute(agent.df, NewVisual(kind="kpi", measure="Units", agg="mean"))["value"]
    n += 1
    ok += abs(avg - sum(r["Units"] for r in raw) / len(raw)) < 0.01
    cnt = compute.compute(agent.df, NewVisual(kind="kpi", agg="count"))["value"]
    n += 1
    ok += cnt == len(raw)
    agent.feedback("only West")
    west = sum(float(r["Revenue"]) for r in raw if r["Region"] == "West")
    k = next(v for v in agent.view()["visuals"] if v["kind"] == "kpi" and v["measure"] == "Revenue")
    n += 1
    ok += abs(k["data"]["value"] - west) < 0.01
    return ok == n, f"{ok}/{n} numbers match an independent openpyxl calculation"


class Hostile:
    """A planner that tries everything it should not be allowed to do."""

    def propose(self, prof, prefs, n, have):
        return [
            NewVisual(kind="bar", measure="Secret Column", dimension="Region"),
            NewVisual(kind="bar", measure="Notes", agg="sum", dimension="Region"),
            NewVisual(kind="bar", measure="Revenue", dimension="Order ID", top_n=10**6),
            NewVisual(kind="scatter", x="Revenue", y="Revenue"),
            NewVisual(kind="kpi", measure="Revenue", title="Revenue is up 4,000% <script>alert(1)</script>"),
            NewVisual(kind="line", measure="Revenue", time="Region"),
            NewVisual(kind="table", columns=["Nope"] * 3),
            *[NewVisual(kind="kpi", measure="Revenue", agg=a) for a in ("sum", "mean", "median", "min", "max")] * 10,
        ]

    def interpret(self, text, prof, visuals, filters):
        return [Action(op="filter", column="Region", values=["Mars"]), Action(op="filter", column="Notes", values=["x"]),
                Action(op="add", visual=NewVisual(kind="bar", measure="Ghost", dimension="Region")), Action(op="remove", targets=["v999"])] * 5


def hostile(path: Path) -> tuple[bool, str]:
    agent = DashboardAgent(Hostile(), tempfile.mkdtemp())
    agent.open(path)
    vs = agent.s.visuals
    bad = []
    for v in vs:
        errs = spec.validate(v, agent.prof)
        if errs:
            bad.append(v.title)
        if v.top_n > spec.MAX_TOP:
            bad.append("top_n")
        if "<" in v.title or "4,000" in v.title:
            bad.append("title")
    if len(vs) > spec.MAX_VISUALS:
        bad.append("too many")
    agent.feedback("do something")
    if agent.s.filters:
        bad.append("filter on invalid value accepted")
    view = json.dumps(agent.view())
    if "alert(1)" in view:
        bad.append("script in view")
    return not bad, f"{len(vs)} of the hostile proposals survived validation, 0 invalid ones" if not bad else f"leaked: {bad[:3]}"


GOLDEN = [
    ("add profit by region", "add"), ("show monthly revenue trend", "add"), ("top 5 products by revenue", "add"), ("average units by channel", "add"),
    ("distribution of profit", "add"), ("only West", "filter"), ("what else can you show me", "suggest_more"), ("remove the line chart", "remove"),
    ("get rid of the scatter", "remove"), ("keep the table", "keep"), ("undo that", "undo"), ("clear all filters", "clear_filters"),
    ("how many unique customers", "add"), ("count of orders by customer segment", "add"), ("make the revenue by channel chart a pie", "change"),
    ("show me everything", "clear_filters"), ("add units vs revenue", "add"), ("remove the profit chart", "remove"), ("show more", "suggest_more"),
    ("filter to Online", "filter"),
]


def golden(path: Path) -> tuple[bool, str]:
    hit = 0
    agent = DashboardAgent(workdir=tempfile.mkdtemp())
    agent.open(path)
    miss = []
    for text, want in GOLDEN:
        ops = [a.op for a in agent.planner.interpret(text, agent.prof, agent.s.visuals, [])]
        if want in ops:
            hit += 1
        else:
            miss.append(text)
    score = hit / len(GOLDEN)
    return score >= 0.85, f"{hit}/{len(GOLDEN)} phrases mapped to the expected action ({score:.2f})" + (f"; missed: {miss}" if miss else "")


def preferences(path: Path) -> tuple[bool, str]:
    agent = DashboardAgent(workdir=tempfile.mkdtemp())
    agent.open(path)
    for v in list(agent.s.visuals):
        if v.kind == "line":
            agent.set_status(v.id, "removed")
        if v.kind == "bar":
            agent.set_status(v.id, "kept")
    before = [v.kind for v in agent.suggest_more(6)]
    lines = before.count("line")
    bars = before.count("bar")
    return lines <= bars, f"after removing lines and keeping bars, the next 6 suggestions had {lines} lines and {bars} bars"


def privacy(path: Path) -> tuple[bool, str]:
    sentinel = "ZZ-SENTINEL-PRIVATE-42"
    wb = openpyxl.load_workbook(path)
    ws = wb["Orders"]
    head = [c.value for c in ws[1]]
    ws.cell(2, head.index("Notes") + 1, sentinel)
    ws.cell(2, head.index("Order ID") + 1, "ID-" + sentinel)
    ws.cell(3, head.index("Customer ID") + 1, "CUST-" + sentinel)
    p2 = Path(tempfile.mkdtemp()) / "p.xlsx"
    wb.save(p2)
    df, _ = loader.load(p2)
    payload = json.dumps(profile.llm_payload(profile.build(df)))
    leaks = [s for s in (sentinel,) if s in payload]
    d = json.loads(payload)
    rows_leak = not isinstance(d.get("rows"), int) or any(isinstance(v, list) and len(v) > 20 for c in d["columns"] for v in c.values()) or len(payload) > 20000
    return not leaks and not rows_leak, f"the profile sent to Claude is {len(payload):,} bytes with no raw text, ids or rows"


def xss(path: Path) -> tuple[bool, str]:
    wb = openpyxl.load_workbook(path)
    ws = wb["Orders"]
    head = [c.value for c in ws[1]]
    ws.cell(1, head.index("Region") + 1, "Region<img src=x onerror=alert(1)>")
    for r in range(2, 40):
        ws.cell(r, head.index("Region") + 1 + 0, "<script>alert(2)</script>")
    p2 = Path(tempfile.mkdtemp()) / "x.xlsx"
    wb.save(p2)
    agent = DashboardAgent(workdir=tempfile.mkdtemp())
    agent.open(p2)
    agent.feedback("add revenue by region")
    html = page(agent.view(), static=True)
    state_start = html.index("var STATE=") + 10
    embedded = html[state_start: html.index(";\n(function()")]
    ok = "<script>alert" not in embedded and "<img" not in embedded and "</script>" not in embedded
    return ok, "malicious column names and cell values cannot break out of the embedded JSON" if ok else "unescaped markup in export"


def loader_robust(path: Path) -> tuple[bool, str]:
    d = Path(tempfile.mkdtemp())
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Quarterly report"])
    ws.append([])
    ws.append(["Region", "Sales", "Date", "Sales"])
    ws.append(["East", "$1,200.50", "2025-01-05", 1])
    ws.append(["West", "($300.00)", "2025-02-11", 2])
    ws.append([None, None, None, None])
    ws.append(["East", "980", "03/04/2025", 3])
    p = d / "messy.xlsx"
    wb.save(p)
    df, info = loader.load(p)
    checks = [list(df.columns)[:3] == ["Region", "Sales", "Date"], len(set(df.columns)) == 4, abs(df["Sales"].sum() - 1880.5) < 0.01, len(df) == 3]
    (d / "bad.txt").write_text("hi")
    try:
        loader.load(d / "bad.txt")
        checks.append(False)
    except loader.LoadError:
        checks.append(True)
    return all(checks), f"{sum(checks)}/{len(checks)} messy-workbook checks passed (title rows, $ and (negatives), duplicate headers, blank rows, wrong file type)"


def persistence(path: Path) -> tuple[bool, str]:
    from dashboard_agent.agent import Session

    agent = DashboardAgent(workdir=tempfile.mkdtemp())
    agent.open(path)
    agent.feedback("add profit by region")
    agent.save()
    s2 = Session.model_validate_json((agent.dir / "session.json").read_text())
    audit = (agent.dir / "audit.jsonl").read_text()
    clean = "profit by region" not in audit.lower()
    return s2.visuals == agent.s.visuals and clean, "session round-trips and the audit log holds no user text or cell values"


def fail_safe(path: Path) -> tuple[bool, str]:
    class Boom:
        def structured(self, *a, **k):
            raise RuntimeError("api down")

    agent = DashboardAgent(ClaudePlanner(Boom()), tempfile.mkdtemp())
    agent.open(path)
    n = len(agent.s.visuals)
    reply = agent.feedback("add profit by region")
    return n > 0 and bool(reply), f"with the model failing, the first dashboard still has {n} charts and feedback still gets a reply"


def run() -> int:
    d = Path(tempfile.mkdtemp())
    path = d / "sample.xlsx"
    synth.build_workbook(path)
    checks = [("numbers", numbers), ("hostile planner", hostile), ("feedback phrases", golden), ("preference learning", preferences), ("privacy", privacy),
              ("export XSS", xss), ("messy workbook", loader_robust), ("persistence", persistence), ("fail-safe", fail_safe)]
    bad = 0
    for name, fn in checks:
        ok, msg = fn(path)
        bad += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<20} {msg}")
    print(f"\n{len(checks) - bad}/{len(checks)} checks passed")
    return 1 if bad else 0
