import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from dashboard_agent import compute, evals, loader, profile, spec, synth
from dashboard_agent.agent import DashboardAgent
from dashboard_agent.planner import ReferencePlanner
from dashboard_agent.server import make_handler
from dashboard_agent.spec import NewVisual
from dashboard_agent.webui import page


@pytest.fixture(scope="module")
def xlsx(tmp_path_factory):
    p = tmp_path_factory.mktemp("d") / "s.xlsx"
    synth.build_workbook(p)
    return p


@pytest.fixture()
def agent(xlsx, tmp_path):
    a = DashboardAgent(ReferencePlanner(), tmp_path)
    a.open(xlsx)
    return a


def test_profile_kinds(xlsx):
    df, _ = loader.load(xlsx)
    p = profile.build(df)
    assert p.col("Revenue").kind == "numeric" and p.col("Region").kind == "category" and p.col("Order Date").kind == "date"
    assert p.col("Order ID").kind == "id" and p.col("Notes").kind == "text"
    assert p.col("Discount").kind == "numeric"


def test_first_dashboard(agent):
    kinds = {v.kind for v in agent.s.visuals}
    assert len(agent.s.visuals) == 12 and {"kpi", "bar", "line"} <= kinds
    assert all(v.status == "pending" for v in agent.s.visuals)


def test_spec_rejects_bad(agent):
    p = agent.prof
    assert spec.validate(NewVisual(kind="bar", measure="Nope", dimension="Region"), p)
    assert spec.validate(NewVisual(kind="bar", measure="Notes", dimension="Region"), p)
    assert spec.validate(NewVisual(kind="scatter", x="Revenue", y="Revenue"), p)
    assert not spec.validate(NewVisual(kind="bar", measure="Revenue", dimension="Region"), p)


def test_titles_never_invent_numbers(agent):
    n = spec.normalize(NewVisual(kind="kpi", measure="Revenue", title="Up 400% <b>x</b>"), agent.prof)
    assert "400" not in n.title and "<" not in n.title


def test_compute_matches(agent):
    total = agent.df["Revenue"].sum()
    assert compute.compute(agent.df, NewVisual(kind="kpi", measure="Revenue"))["value"] == pytest.approx(total)


def test_add_remove_keep_undo(agent):
    n = len(agent.s.visuals)
    assert "Added" in agent.feedback("add profit by region")
    assert len(agent.s.visuals) == n + 1
    assert agent.s.visuals[-1].status == "kept"
    agent.feedback("remove the line chart")
    assert all(v.status == "removed" for v in agent.s.visuals if v.kind == "line")
    agent.feedback("undo")
    assert not any(v.status == "removed" for v in agent.s.visuals if v.kind == "line")


def test_filter_and_clear(agent):
    agent.feedback("only West")
    v = agent.view()
    assert v["filtered_rows"] < v["rows"]
    assert "Mars" not in agent.feedback("only Mars") or not [f for f in agent.s.filters if "Mars" in f.values]
    agent.feedback("clear filters")
    assert agent.s.filters == []


def test_finalize_drops_unreviewed(agent):
    agent.set_status(agent.s.visuals[0].id, "kept")
    agent.finalize()
    assert [v.status for v in agent.s.visuals].count("kept") == 1
    assert all(v.status in ("kept", "removed") for v in agent.s.visuals)


def test_suggest_no_duplicates(agent):
    agent.suggest_more(5)
    sigs = [spec.signature(v) for v in agent.s.visuals]
    assert len(sigs) == len(set(sigs))


def test_clarify_on_nonsense(agent):
    assert agent.feedback("")
    before = len(agent.s.visuals)
    agent.feedback("blorp flarb")
    assert len(agent.s.visuals) == before


def test_export_is_escaped(agent):
    html = page(agent.view(), static=True)
    assert "</script><script" not in html and html.count("</script>") == 1


def test_server_security(xlsx, tmp_path):
    a = DashboardAgent(ReferencePlanner(), tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(a, tmp_path))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def req(path, data=None, headers=None):
        r = urllib.request.Request(base + path, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    try:
        assert req("/")[0] == 200
        assert req("/api/sample", b"{}")[0] == 403  # no custom header
        assert req("/api/state", None, {"Host": "evil.example"})[0] == 403
        h = {"X-Requested-With": "dashboard"}
        assert req("/api/upload", b"x", {**h, "X-Filename": "a.exe"})[0] == 400
        code, body = req("/api/sample", b"{}", h)
        assert code == 200 and json.loads(body)["state"]["loaded"]
        code, body = req("/api/feedback", json.dumps({"text": "add profit by region"}).encode(), h)
        assert code == 200
        assert req("/export")[0] == 200
        assert req("/api/visual", json.dumps({"id": "zzz", "status": "kept"}).encode(), h)[0] == 400
    finally:
        srv.shutdown()


@pytest.mark.parametrize("name", ["numbers", "hostile", "golden", "preferences", "privacy", "xss", "loader_robust", "persistence", "fail_safe"])
def test_evals(name, xlsx):
    ok, msg = getattr(evals, name)(Path(xlsx))
    assert ok, msg


def test_claude_schemas_build_offline(monkeypatch):
    from dashboard_agent._kit.llm import ClaudeLLM
    from dashboard_agent.planner import FeedbackPlan, ProposalSet

    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    llm = ClaudeLLM()
    for schema in (ProposalSet, FeedbackPlan):
        assert llm._chat.with_structured_output(schema, method="json_schema", include_raw=True) is not None
