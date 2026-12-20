"""Load an Excel or CSV file safely and turn it into a clean table. Never executes anything from the file: macros are not run,
formulas are read as their last saved values, and size limits protect against zip bombs."""

import re
import zipfile
from pathlib import Path

import pandas as pd

MAX_BYTES = 25 * 1024 * 1024
MAX_UNCOMPRESSED = 300 * 1024 * 1024
MAX_ROWS = 200_000
MAX_COLS = 80
ALLOWED = {".xlsx", ".xlsm", ".csv"}
NUM_STRIP = re.compile(r"[,$€£\s]")


class LoadError(ValueError):
    pass


def _check(path: Path) -> None:
    if path.suffix.lower() not in ALLOWED:
        raise LoadError(f"unsupported file type '{path.suffix}'. Use .xlsx, .xlsm or .csv")
    if not path.is_file():
        raise LoadError("file not found")
    if path.stat().st_size > MAX_BYTES:
        raise LoadError("file is larger than 25 MB")
    if path.suffix.lower() != ".csv":
        try:
            with zipfile.ZipFile(path) as z:
                if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED:
                    raise LoadError("workbook expands to more than 300 MB")
        except zipfile.BadZipFile as e:
            raise LoadError("not a valid Excel file") from e


def _to_number(s: pd.Series) -> pd.Series | None:
    """Parse '$1,234.50', '10%', '(45)' into numbers when almost everything in the column looks numeric."""
    nn = s.dropna()
    if nn.empty:
        return None
    txt = nn.astype(str).str.strip()
    neg = txt.str.match(r"^\(.*\)$")
    clean = txt.str.replace(r"[()]", "", regex=True).str.replace("%", "", regex=False).map(lambda v: NUM_STRIP.sub("", v))
    num = pd.to_numeric(clean, errors="coerce")
    if num.notna().mean() < 0.9:
        return None
    num[neg] = -num[neg]
    out = pd.Series(index=s.index, dtype="float64")
    out.loc[nn.index] = num
    return out


def _to_date(s: pd.Series) -> pd.Series | None:
    nn = s.dropna()
    if nn.empty:
        return None
    sample = nn.astype(str).head(200)
    if not sample.str.contains(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}|\d{4}-\d{2}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}", regex=True).mean() > 0.8:
        return None
    parsed = pd.to_datetime(s, errors="coerce", format="mixed")
    return parsed if parsed.notna().sum() >= 0.9 * len(nn) else None


def load(path: str | Path, sheet: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Returns (table, info). info has sheet, sheets, notes."""
    p = Path(path)
    _check(p)
    notes: list[str] = []
    if p.suffix.lower() == ".csv":
        raw = pd.read_csv(p, header=None, dtype=object, nrows=MAX_ROWS + 1, encoding_errors="replace")
        sheets, chosen = ["csv"], "csv"
    else:
        xl = pd.ExcelFile(p, engine="openpyxl")
        sheets = list(xl.sheet_names)
        if sheet and sheet not in sheets:
            raise LoadError(f"no sheet named '{sheet}'")
        frames = {n: pd.read_excel(xl, sheet_name=n, header=None, dtype=object, nrows=MAX_ROWS + 1) for n in ([sheet] if sheet else sheets)}
        chosen = sheet or max(frames, key=lambda n: frames[n].size)
        raw = frames[chosen]
        if len(sheets) > 1 and not sheet:
            notes.append(f"Workbook has {len(sheets)} sheets. Using '{chosen}', the largest. Pick another sheet from the menu on the left.")
    raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if raw.empty:
        raise LoadError("the sheet has no data")
    hdr = next((i for i in range(min(len(raw), 15)) if raw.iloc[i].notna().sum() >= max(2, 0.6 * raw.notna().sum(axis=1).max())), 0)
    if hdr:
        notes.append(f"Header found on row {hdr + 1}. Rows above it were ignored.")
    cols, seen = [], {}
    for i, c in enumerate(raw.iloc[hdr]):
        name = re.sub(r"\s+", " ", str(c).strip()) if pd.notna(c) and str(c).strip() else f"Column {i + 1}"
        seen[name] = seen.get(name, 0) + 1
        cols.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    df = raw.iloc[hdr + 1:].copy()
    df.columns = cols
    df = df.reset_index(drop=True)
    if len(df) > MAX_ROWS:
        df = df.head(MAX_ROWS)
        notes.append(f"Only the first {MAX_ROWS:,} rows were used.")
    if df.shape[1] > MAX_COLS:
        df = df.iloc[:, :MAX_COLS]
        notes.append(f"Only the first {MAX_COLS} columns were used.")
    pct = []
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_datetime64_any_dtype(s):
            continue
        if s.map(lambda v: hasattr(v, "year") and not isinstance(v, str)).mean() > 0.9:
            df[c] = pd.to_datetime(s, errors="coerce")
            continue
        d = _to_date(s) if s.dtype == object else None
        if d is not None:
            df[c] = d
            continue
        n = _to_number(s)
        if n is not None:
            if s.dropna().astype(str).str.contains("%").mean() > 0.5:
                pct.append(c)
            df[c] = n
        else:
            df[c] = s.map(lambda v: str(v).strip() if pd.notna(v) else None)
    if pct:
        notes.append("Percent columns were read as plain numbers (10% becomes 10): " + ", ".join(pct) + ".")
    empties = [c for c in df.columns if df[c].isna().mean() > 0.5]
    if empties:
        notes.append("Mostly empty columns: " + ", ".join(empties) + ".")
    return df, {"sheet": chosen, "sheets": sheets, "notes": notes}


def formula_warning(path: str | Path, sheet: str) -> str | None:
    """Excel files saved by tools that never calculated formulas hold no values for them."""
    p = Path(path)
    if p.suffix.lower() == ".csv":
        return None
    from openpyxl import load_workbook

    try:
        f = load_workbook(p, read_only=True, data_only=False)[sheet]
        v = load_workbook(p, read_only=True, data_only=True)[sheet]
        missing = 0
        for rf, rv in zip(f.iter_rows(max_row=2000), v.iter_rows(max_row=2000), strict=False):
            for a, b in zip(rf, rv, strict=False):
                if isinstance(a.value, str) and a.value.startswith("=") and b.value is None:
                    missing += 1
        return f"{missing} formula cells have no saved value. Open the file in Excel, save it, and upload it again." if missing else None
    except Exception:  # noqa: BLE001
        return None
