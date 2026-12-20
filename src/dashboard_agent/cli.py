import argparse
import sys
import tempfile
from pathlib import Path

from dashboard_agent import synth
from dashboard_agent.agent import DashboardAgent
from dashboard_agent.planner import ClaudePlanner, ReferencePlanner
from dashboard_agent.webui import page


def _agent(mode: str, workdir: str) -> DashboardAgent:
    if mode == "claude":
        from dashboard_agent._kit.llm import ClaudeLLM, load_env

        load_env()
        return DashboardAgent(ClaudePlanner(ClaudeLLM()), workdir)
    return DashboardAgent(ReferencePlanner(), workdir)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dashboard-builder-agent", description="Upload an Excel file, get a dashboard, ask for changes in plain English.")
    ap.add_argument("--mode", choices=["reference", "claude"], default="reference", help="reference works offline; claude needs ANTHROPIC_API_KEY")
    ap.add_argument("--workdir", default="runtime")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="open the web app on localhost")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    s.add_argument("--file", help="optionally open a file straight away")
    b = sub.add_parser("build", help="build a dashboard HTML file from an Excel or CSV file without opening the app")
    b.add_argument("file")
    b.add_argument("-o", "--out", default="out/dashboard.html")
    b.add_argument("--ask", action="append", default=[], help="feedback to apply, e.g. --ask 'add profit by region' (repeatable)")
    g = sub.add_parser("sample", help="write the synthetic sample workbook")
    g.add_argument("-o", "--out", default="sample_data/pelican_row_sample.xlsx")
    sub.add_parser("eval", help="run the evaluation suite")
    a = ap.parse_args(argv)

    if a.cmd == "eval":
        from dashboard_agent.evals import run

        return run()
    if a.cmd == "sample":
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        synth.build_workbook(out)
        print(f"wrote {out}")
        return 0
    agent = _agent(a.mode, a.workdir if a.cmd == "serve" else tempfile.mkdtemp(prefix="dashboard_"))
    if a.cmd == "build":
        agent.open(a.file)
        for q in a.ask:
            print(f"> {q}\n  {agent.feedback(q)}")
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page(agent.view(), static=True))
        print(f"wrote {out} ({len([v for v in agent.s.visuals if v.status != 'removed'])} charts)")
        return 0
    from dashboard_agent.server import serve

    if a.file:
        agent.open(a.file)
    serve(agent, a.port, not a.no_browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
