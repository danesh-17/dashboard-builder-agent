<p align="center">
  <img src="docs/banner.svg" alt="Dashboard Builder Agent" width="100%"/>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="python"/>
  <img src="https://img.shields.io/badge/pandas-computes%20every%20number-150458?style=for-the-badge&logo=pandas&logoColor=white" alt="pandas"/>
  <img src="https://img.shields.io/badge/Claude-picks%20the%20charts-D97757?style=for-the-badge" alt="claude"/>
  <img src="https://img.shields.io/badge/no%20DAX-no%20analyst-7c3aed?style=for-the-badge" alt="no dax"/>
  <img src="https://img.shields.io/badge/data-100%25%20synthetic-f9c74f?style=for-the-badge&labelColor=555" alt="synthetic"/>
</p>

<h3 align="center">📤 Upload Excel &nbsp;→&nbsp; 📊 First dashboard &nbsp;→&nbsp; ⭐ Keep what you like &nbsp;→&nbsp; 💬 Ask for more in plain English &nbsp;→&nbsp; 📦 Export</h3>

---

## 💜 What is this?

A small web app that turns an Excel or CSV file into a dashboard **without an analyst and without writing DAX**.

1. You drop in a workbook.
2. It profiles the columns and draws a first dashboard (KPIs, trends, breakdowns, distributions).
3. You **keep** the charts you like, **remove** the ones you don't, and type what's missing: *"add profit by region"*, *"only West"*, *"make that a pie"*.
4. It learns from what you keep and remove, so **Suggest more** gets better as you go.
5. You export one self-contained HTML file to share.

> 🧪 **All sample data is fictional** (a made-up brand, "Pelican Row", 1,500 synthetic orders). The agent runs fully offline in
> `reference` mode; `--mode claude` lets Claude choose the charts and read your feedback.

## 📸 How to use it

### 1️⃣ Open the app and drop in your file

```bash
dashboard-builder-agent serve
```

<p align="center"><img src="docs/1-upload.png" alt="Upload screen" width="92%"/></p>

Drag in an `.xlsx`, `.xlsm` or `.csv`, or click **Try a sample workbook**.

### 2️⃣ Get a first dashboard in seconds

<p align="center"><img src="docs/2-first-dashboard.png" alt="First dashboard" width="92%"/></p>

Every chart starts as **Suggested** (dashed border). Press **How?** on any chart to see exactly how its number was computed.

### 3️⃣ Keep, remove, and ask for anything else

<p align="center"><img src="docs/3-feedback.png" alt="Feedback in action" width="92%"/></p>

| You do this | What happens |
|---|---|
| ☆ **Keep** / ✕ **Remove** | Marks the chart. Removed charts go to a drawer where you can **Restore** them. |
| Type *"add profit by region"* | A new chart is validated against your real columns, computed, and added as **Kept**. |
| Type *"only West"* | A filter chip appears and **every** chart recomputes. |
| Type *"make the revenue by channel chart a pie"* | Changes that one chart. |
| **Suggest more** | Adds new ideas, ranked by what you have kept and removed so far. |
| **Undo** | Steps back, including filters and removals. |

### 4️⃣ Keep only your picks and export

<p align="center"><img src="docs/4-final.png" alt="Final dashboard" width="92%"/></p>

**Keep only my picks** drops everything you did not star. **Export HTML** downloads a single file with the data embedded. It opens
anywhere, with no server and no upload.

## 🧭 How it works

```mermaid
flowchart LR
    X([📤 Excel / CSV]) --> L[🧹 Load and clean<br/>header row · $ and % · dates]
    L --> P[🔍 Profile columns<br/>numeric · date · category · id · text]
    P --> M{🧠 Planner<br/>reference or Claude}
    M --> V[🛡️ Validate every spec<br/>real columns · valid aggregation]
    V --> C[🧮 pandas computes<br/>every number]
    C --> U[🖥️ Dashboard]
    U -- keep / remove / ask --> F[💬 Feedback]
    F --> M
    classDef code fill:#fff3bf,stroke:#f08c00,color:#5c3d00;
    classDef llm fill:#e9d8fd,stroke:#7c3aed,color:#3b0764;
    class L,P,V,C code
    class M llm
```

**The key design choice: the model never produces a number.** It only proposes *what to chart* as a small spec. Code checks the spec
against your real columns, rejects anything invalid, and pandas does all the arithmetic. A model can be wrong about taste, but it can't
invent a column, a total or a percentage.

## 🛡️ What the guardrails enforce

| | Rule | How |
|---|---|---|
| 🧮 | **Numbers come from code only** | Specs hold column names and an aggregation; `compute.py` calculates. |
| 🧱 | **No invented columns or nonsense maths** | `validate()` rejects unknown columns, summing text, a scatter of a column against itself, and so on. |
| 🔢 | **Titles can't make up facts** | A title containing digits the data doesn't support is replaced by an auto-generated one. |
| 🙈 | **Private data stays local** | Claude sees column names, types, ranges and short category lists only, never rows, IDs, or free-text columns such as notes or customer names. |
| 🧾 | **Metadata-only audit log** | `runtime/audit.jsonl` records events and counts, never cell values or what you typed. |
| 🌐 | **Safe local server** | Binds to `127.0.0.1`, checks the Host header, requires a custom header on every POST, 25 MB and file-type limits. |
| 🧯 | **Safe export** | Data is embedded as escaped JSON and rendered with text nodes, so a malicious cell like `<script>` stays text. |
| 💥 | **Fails safe** | If the model errors, you still get the reference dashboard and a reply. |

## ✅ Evaluations

`dashboard-builder-agent eval` runs checks that do not trust the code they grade:

```text
PASS  numbers              8/8 numbers match an independent openpyxl calculation
PASS  hostile planner      invented columns, text sums, huge top_n, 100 charts, <script> titles: all rejected or clamped
PASS  feedback phrases     20/20 phrases mapped to the expected action
PASS  preference learning  after removing lines and keeping bars, the next suggestions were bars
PASS  privacy              the profile sent to Claude has no raw text, ids or rows
PASS  export XSS           malicious column names and cell values cannot break out of the embedded JSON
PASS  messy workbook       title rows, $ and (negatives), duplicate headers, blank rows, wrong file type
PASS  persistence          session round-trips; the audit log holds no user text or cell values
PASS  fail-safe            with the model failing, the dashboard and replies still work
```

<details>
<summary>🔎 A real finding the privacy eval caught during development</summary>

The first version classified a free-text **Notes** column with few distinct values as a *category*, which meant those values would
have been offered to Claude. The eval planted a sentinel string in that column and found it in the payload. Free-text and
personal-name columns are now never treated as categories and never leave your machine.

</details>

## 🚀 Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

dashboard-builder-agent serve            # opens http://127.0.0.1:8765
dashboard-builder-agent sample           # writes sample_data/pelican_row_sample.xlsx
dashboard-builder-agent build my.xlsx --ask "add profit by region" -o out/dashboard.html   # no browser needed
dashboard-builder-agent eval && pytest -q && ruff check .
```

To let Claude choose charts and interpret feedback:

```bash
cp .env.example .env     # add ANTHROPIC_API_KEY
dashboard-builder-agent --mode claude serve
```

## 💬 Things you can say

`add profit by region` · `show monthly revenue trend` · `top 5 products by revenue` · `average discount by channel` ·
`units vs revenue` · `distribution of profit` · `how many unique customers` · `only West` · `clear filters` · `remove the scatter` ·
`keep the table` · `make the revenue by channel chart a pie` · `what else can you show me` · `undo`

## ⚠️ Honest limits

- **It is not a full BI tool.** There are seven chart types, categorical filters, and one table at a time. No joins across sheets, no
  calculated measures, no scheduled refresh.
- **The offline planner is pattern-based.** It handles the phrases above and asks you to rephrase otherwise. `--mode claude` is
  more flexible, but **it has not been run live in this repo's tests**; only its schemas and its failure fallback are tested.
- **Formulas without cached values** (a file never opened in Excel) read as empty; the app warns you.
- **Charts are drawn with plain SVG**, limited to 50 bars, 500 scatter points and 20 table rows per chart, and files up to 200k rows.
- **Evaluated only on synthetic data.** Try it on your own files before relying on it, and don't upload data you aren't allowed to process.

## 🗂️ Project layout

```
src/dashboard_agent/
  loader.py    messy Excel → clean table      profile.py   column types and privacy rules
  spec.py      chart specs + validation       compute.py   all arithmetic (pandas)
  planner.py   reference + Claude planners    agent.py     feedback, undo, preferences, session
  server.py    safe local web server          static/      the single-page UI
  evals.py     independent checks             synth.py     fictional Pelican Row data
```

MIT licensed. Pelican Row is fictional and unaffiliated with any real brand.
