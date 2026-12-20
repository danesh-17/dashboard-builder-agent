"""The dashboard agent: owns the dashboard, validates everything a planner proposes, applies user feedback, learns preferences, and persists the session.

Nothing a planner returns reaches the screen until it passes validation against the real columns, and every number is computed here by compute.py."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from pydantic import BaseModel

from dashboard_agent import compute, loader, profile, spec
from dashboard_agent.planner import Action, Planner, Preferences, ReferencePlanner
from dashboard_agent.profile import Profile
from dashboard_agent.spec import MAX_VISUALS, Filter, NewVisual, VisualSpec

INITIAL = 12


class Session(BaseModel):
    source: str = ""
    sheet: str = ""
    visuals: list[VisualSpec] = []
    filters: list[Filter] = []
    prefs: Preferences = Preferences()
    chat: list[dict] = []
    counter: int = 0


class DashboardAgent:
    def __init__(self, planner: Planner | None = None, workdir: str | Path = "runtime"):
        self.planner = planner or ReferencePlanner()
        self.dir = Path(workdir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.df: pd.DataFrame | None = None
        self.prof: Profile | None = None
        self.info: dict = {}
        self.s = Session()
        self.undo_stack: list[str] = []

    # ------------------------------------------------------------------ data
    def open(self, path: str | Path, sheet: str | None = None, name: str | None = None) -> None:
        self.df, self.info = loader.load(path, sheet)
        warn = loader.formula_warning(path, self.info["sheet"])
        if warn:
            self.info["notes"].append(warn)
        self.prof = profile.build(self.df)
        self.s = Session(source=name or Path(path).name, sheet=self.info["sheet"])
        self.undo_stack = []
        self._log("open", rows=len(self.df), cols=self.df.shape[1])
        self.add_visuals(self.planner.propose(self.prof, self.s.prefs, INITIAL, []), INITIAL)
        self.say("assistant", f"I read {len(self.df):,} rows and {self.df.shape[1]} columns and built a first dashboard. Keep what you like, remove what you don't, or ask me for anything else.")

    def _need(self) -> None:
        if self.df is None:
            raise RuntimeError("no file loaded")

    # ------------------------------------------------------------------ visuals
    def _sigs(self, include_removed: bool = True) -> list[tuple]:
        return [spec.signature(v) for v in self.s.visuals if include_removed or v.status != "removed"]

    def add_visuals(self, proposals: list[NewVisual], limit: int, status: str = "pending") -> list[VisualSpec]:
        added: list[VisualSpec] = []
        for p in proposals:
            if len(added) >= limit or len([v for v in self.s.visuals if v.status != "removed"]) >= MAX_VISUALS:
                break
            v = self._admit(p, status)
            if v:
                added.append(v)
        return added

    def _admit(self, p: NewVisual, status: str = "pending") -> VisualSpec | None:
        if spec.validate(p, self.prof):
            return None
        n = spec.normalize(p, self.prof)
        if spec.signature(n) in self._sigs():
            return None
        self.s.counter += 1
        v = VisualSpec(**n.model_dump(exclude={"id", "status"}), id=f"v{self.s.counter}", status=status)
        self.s.visuals.append(v)
        return v

    def _snapshot(self) -> None:
        self.undo_stack.append(self.s.model_dump_json())
        del self.undo_stack[:-20]

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        chat = self.s.chat
        self.s = Session.model_validate_json(self.undo_stack.pop())
        self.s.chat = chat
        return True

    def get(self, vid: str) -> VisualSpec | None:
        return next((v for v in self.s.visuals if v.id == vid), None)

    def set_status(self, vid: str, status: str, snap: bool = True) -> bool:
        v = self.get(vid)
        if not v or status not in ("pending", "kept", "removed"):
            return False
        if snap:
            self._snapshot()
        if status == "kept" and v.status != "kept":
            self.s.prefs.note(v, True)
        if status == "removed" and v.status != "removed":
            self.s.prefs.note(v, False)
        v.status = status  # type: ignore[assignment]
        self._log("status", visual=v.kind, status=status)
        return True

    def finalize(self) -> int:
        """Drop everything the user has not kept."""
        self._snapshot()
        n = 0
        for v in self.s.visuals:
            if v.status == "pending":
                v.status = "removed"
                n += 1
        return n

    def suggest_more(self, n: int = 3) -> list[VisualSpec]:
        self._snapshot()
        got = self.add_visuals(self.planner.propose(self.prof, self.s.prefs, n, self._sigs()), n)
        self._log("suggest", added=len(got))
        return got

    # ------------------------------------------------------------------ feedback
    def say(self, who: str, text: str) -> None:
        self.s.chat.append({"who": who, "text": text})
        del self.s.chat[:-40]

    def feedback(self, text: str) -> str:
        self._need()
        text = (text or "").strip()[:500]
        if not text:
            return "Tell me what you'd like to change."
        self.say("user", text)
        try:
            actions = self.planner.interpret(text, self.prof, [v for v in self.s.visuals], [f.model_dump() for f in self.s.filters])
        except Exception:  # noqa: BLE001
            actions = [Action(op="clarify", note="I could not process that request. Try rephrasing it, for example 'add profit by region'.")]
        if not any(a.op == "undo" for a in actions):
            self._snapshot()
        notes = [self._apply(a) for a in actions[:6]]
        reply = " ".join(n for n in notes if n) or "Nothing changed."
        self.say("assistant", reply)
        self._log("feedback", ops=",".join(a.op for a in actions))
        return reply

    def _apply(self, a: Action) -> str:
        if a.op == "clarify":
            return a.note or "Could you say more?"
        if a.op == "undo":
            return "Undone." if self.undo() else "Nothing to undo."
        if a.op == "suggest_more":
            got = self.add_visuals(self.planner.propose(self.prof, self.s.prefs, 3, self._sigs()), 3)
            return ("Added: " + "; ".join(v.title for v in got) + ".") if got else "I have no more ideas that are not already on the dashboard."
        if a.op in ("remove", "keep"):
            n = 0
            goal = "removed" if a.op == "remove" else "kept"
            for vid in a.targets:
                if self.get(vid) and self.get(vid).status != goal and self.set_status(vid, goal, snap=False):
                    n += 1
            return f"{'Removed' if a.op == 'remove' else 'Kept'} {n} chart{'s' if n != 1 else ''}." if n else "Those charts were already " + ("removed." if a.op == "remove" else "kept.")
        if a.op == "add":
            if not a.visual:
                return "I did not get a chart to add."
            errs = spec.validate(a.visual, self.prof)
            if errs:
                return "I can't draw that: " + errs[0] + "."
            if len([v for v in self.s.visuals if v.status != "removed"]) >= MAX_VISUALS:
                return f"The dashboard is full ({MAX_VISUALS} charts). Remove one first."
            n = spec.normalize(a.visual, self.prof)
            existing = next((v for v in self.s.visuals if spec.signature(v) == spec.signature(n)), None)
            if existing:
                if existing.status == "removed":
                    existing.status = "kept"
                    return f"Brought back: {existing.title}."
                return f"That chart is already on the dashboard: {existing.title}."
            v = self._admit(a.visual, "kept")
            return f"Added: {v.title}." if v else "I couldn't add that chart."
        if a.op == "change":
            t = self.get(a.targets[0]) if a.targets else None
            if not t or not a.visual:
                return "I could not find that chart."
            errs = spec.validate(a.visual, self.prof)
            if errs:
                return "I can't make that change: " + errs[0] + "."
            n = spec.normalize(a.visual, self.prof)
            keep = {"id": t.id, "status": t.status}
            i = self.s.visuals.index(t)
            self.s.visuals[i] = VisualSpec(**n.model_dump(exclude={"id", "status"}), **keep)
            return f"Changed it to: {self.s.visuals[i].title}."
        if a.op == "filter":
            c = self.prof.col(a.column)
            if not c or c.kind != "category":
                return "I can only filter on category columns."
            vals = [v for v in a.values if v in c.values]
            if not vals:
                return f"'{a.column}' has no such value. Options: {', '.join(c.values[:8])}."
            self.s.filters = [f for f in self.s.filters if f.column != a.column] + [Filter(column=a.column, values=vals)]
            return f"Filtered to {a.column} = {', '.join(vals)}. Every chart updated."
        if a.op == "clear_filters":
            self.s.filters = []
            return "Filters cleared."
        return ""

    def remove_filter(self, column: str) -> None:
        self._snapshot()
        self.s.filters = [f for f in self.s.filters if f.column != column]

    # ------------------------------------------------------------------ output
    def view(self) -> dict:
        """Everything the UI needs. Numbers come from compute.py."""
        if self.df is None:
            return {"loaded": False}
        fdf = compute.apply_filters(self.df, self.s.filters)
        vis = []
        for v in self.s.visuals:
            d = v.model_dump()
            d["data"] = compute.compute(fdf, v) if v.status != "removed" else None
            d["explain"] = spec.explain(v, len(fdf), len(self.df))
            vis.append(d)
        return {"loaded": True, "source": self.s.source, "sheet": self.info.get("sheet"), "sheets": self.info.get("sheets", []), "rows": len(self.df),
                "filtered_rows": len(fdf), "columns": [{"name": c.name, "kind": c.kind} for c in self.prof.columns], "notes": self.info.get("notes", []),
                "visuals": vis, "filters": [f.model_dump() for f in self.s.filters],
                "categories": {c.name: c.values for c in self.prof.of("category") if c.unique <= 30}, "chat": self.s.chat, "can_undo": bool(self.undo_stack),
                "mode": type(self.planner).__name__.replace("Planner", "").lower(), "hints": self.hints()}

    def hints(self) -> list[str]:
        nums = [c.name for c in sorted(self.prof.of("numeric"), key=lambda c: -profile.measure_rank(c)) if not profile.is_rate(c.name)]
        cats = [c for c in self.prof.of("category") if 2 <= c.unique <= 30]
        h = []
        if len(nums) > 1 and cats:
            h.append(f"Add {nums[1].lower()} by {cats[0].name.lower()}")
        if nums and self.prof.of("date"):
            h.append(f"Show {nums[0].lower()} over time")
        if nums and len(cats) > 1:
            h.append(f"Top 5 {cats[1].name.lower()} by {nums[0].lower()}")
        if cats and cats[0].values:
            h.append(f"Only {cats[0].values[0]}")
        h.append("What else can you show me?")
        return h

    def save(self) -> None:
        (self.dir / "session.json").write_text(self.s.model_dump_json(indent=1))

    def _log(self, event: str, **kw) -> None:
        with (self.dir / "audit.jsonl").open("a") as f:  # metadata only: never column values or user text
            f.write(json.dumps({"ts": datetime.now(UTC).isoformat(timespec="seconds"), "event": event, **{k: v for k, v in kw.items() if not isinstance(v, str) or len(v) < 40}}) + "\n")


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name).name)[:80] or "upload"
