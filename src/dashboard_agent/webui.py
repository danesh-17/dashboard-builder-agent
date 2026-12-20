"""HTML for the web UI and the static export. The same page serves both. Data is embedded as JSON with '<' escaped so cell text can never close the script tag."""

import json
from importlib import resources

PLACEHOLDER = "/*__STATE__*/null"


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def page(state: dict | None, static: bool = False) -> str:
    html = resources.files("dashboard_agent").joinpath("static/index.html").read_text()
    if static and state:
        state = {**state, "visuals": [v for v in state["visuals"] if v["status"] != "removed"], "chat": [], "static": True}
    return html.replace(PLACEHOLDER, _json(state))
