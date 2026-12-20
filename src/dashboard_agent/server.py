"""Local web server (stdlib only). Binds to 127.0.0.1, checks the Host header, requires a custom header on every POST, and caps uploads."""

import json
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from dashboard_agent import loader, synth
from dashboard_agent.agent import DashboardAgent, safe_name
from dashboard_agent.webui import page

MAX_UPLOAD = 25 * 1024 * 1024
ALLOWED_HOSTS = re.compile(r"^(127\.0\.0\.1|localhost)(:\d+)?$")


def make_handler(agent: DashboardAgent, workdir: Path):
    lock = threading.Lock()

    class H(BaseHTTPRequestHandler):
        server_version = "DashboardBuilder"

        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _host_ok(self) -> bool:
            return bool(ALLOWED_HOSTS.match(self.headers.get("Host", "")))

        def do_GET(self):  # noqa: N802
            if not self._host_ok():
                return self._json({"error": "bad host"}, 403)
            path = self.path.split("?")[0]
            with lock:
                if path == "/":
                    return self._send(200, page(agent.view() if agent.df is not None else None).encode(), "text/html; charset=utf-8",
                                      {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:"})
                if path == "/api/state":
                    return self._json(agent.view())
                if path == "/export":
                    if agent.df is None:
                        return self._json({"error": "nothing to export"}, 400)
                    html = page(agent.view(), static=True).encode()
                    return self._send(200, html, "text/html; charset=utf-8", {"Content-Disposition": 'attachment; filename="dashboard.html"'})
            self._json({"error": "not found"}, 404)

        def do_POST(self):  # noqa: N802
            if not self._host_ok():
                return self._json({"error": "bad host"}, 403)
            if self.headers.get("X-Requested-With") != "dashboard":
                return self._json({"error": "missing header"}, 403)
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD:
                return self._json({"error": "That file is over the 25 MB limit."}, 413)
            raw = self.rfile.read(n) if n else b""
            path = self.path.split("?")[0]
            try:
                with lock:
                    return self._post(path, raw)
            except loader.LoadError as e:
                return self._json({"error": str(e)}, 400)
            except Exception:  # noqa: BLE001
                return self._json({"error": "Something went wrong handling that request."}, 500)

        def _body(self, raw: bytes) -> dict:
            try:
                d = json.loads(raw or b"{}")
                return d if isinstance(d, dict) else {}
            except ValueError:
                return {}

        def _post(self, path: str, raw: bytes):
            if path == "/api/upload":
                name = safe_name(unquote(self.headers.get("X-Filename", "upload.xlsx")))
                if Path(name).suffix.lower() not in loader.ALLOWED:
                    return self._json({"error": "Please upload an .xlsx, .xlsm or .csv file."}, 400)
                dest = workdir / "upload" / name
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(raw)
                agent.open(dest, name=name)
            elif path == "/api/sample":
                dest = workdir / "upload" / "pelican_row_sample.xlsx"
                dest.parent.mkdir(exist_ok=True)
                synth.build_workbook(dest)
                agent.open(dest, name="pelican_row_sample.xlsx")
            elif agent.df is None:
                return self._json({"error": "Upload a file first."}, 400)
            else:
                b = self._body(raw)
                if path == "/api/feedback":
                    agent.feedback(str(b.get("text", "")))
                elif path == "/api/visual":
                    if not agent.set_status(str(b.get("id", "")), str(b.get("status", ""))):
                        return self._json({"error": "unknown chart"}, 400)
                elif path == "/api/undo":
                    agent.undo()
                elif path == "/api/suggest":
                    got = agent.suggest_more()
                    agent.say("assistant", ("Added: " + "; ".join(v.title for v in got) + ".") if got else "I have no more ideas that are not already on the dashboard.")
                elif path == "/api/finalize":
                    n = agent.finalize()
                    agent.say("assistant", f"Dropped {n} charts you had not kept." if n else "Everything left is already kept.")
                elif path == "/api/filter/remove":
                    agent.remove_filter(str(b.get("column", "")))
                elif path == "/api/sheet":
                    agent.open(workdir / "upload" / safe_name(agent.s.source), sheet=str(b.get("sheet", "")), name=agent.s.source)
                else:
                    return self._json({"error": "not found"}, 404)
            agent.save()
            return self._json({"state": agent.view()})

    return H


def serve(agent: DashboardAgent, port: int = 8765, open_browser: bool = True) -> None:
    workdir = agent.dir
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(agent, workdir))
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    print(f"Dashboard Builder running at {url}  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser

        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def temp_agent(planner=None) -> DashboardAgent:
    return DashboardAgent(planner, tempfile.mkdtemp(prefix="dashboard_"))
