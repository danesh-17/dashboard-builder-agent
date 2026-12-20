"""Synthetic retail workbook for a fictional brand ("Pelican Row"). Two sheets, deliberately a little messy like real exports:
discounts are text such as "10%", some cells are blank, and a free-text notes column and customer ids are included."""

import math
import random
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook

REGIONS = {"Northeast": 1.25, "Southeast": 1.0, "Midwest": 0.8, "West": 1.1}
CHANNELS = {"Online": 1.3, "Retail store": 1.0, "Wholesale": 0.6}
PRODUCTS = {"Polos": [("Harbor Polo", 78, 0.34), ("Dune Polo", 72, 0.33)], "Outerwear": [("Windward Jacket", 220, 0.42), ("Marina Fleece", 135, 0.4)],
            "Shorts": [("Regatta Shorts", 68, 0.36), ("Coastal Chino Short", 74, 0.35)], "Accessories": [("Pelican Cap", 34, 0.5), ("Deck Belt", 48, 0.48)],
            "Dresses": [("Salt Air Dress", 148, 0.4), ("Tidewater Sundress", 128, 0.41)]}
SEGMENTS = ["Loyalty gold", "Loyalty silver", "New customer", "Guest"]
NOTES = ["Gift order", "Customer asked for fast shipping", "Repeat buyer", "", "", "", "Promo applied at checkout", "Size exchange later"]
START, END = date(2025, 1, 1), date(2026, 6, 30)


def season(d: date, cat: str) -> float:
    m = d.timetuple().tm_yday / 365 * 2 * math.pi
    if cat == "Outerwear":
        return 1 + 0.6 * math.cos(m - math.pi * 1.1)  # winter peak
    if cat in ("Shorts", "Dresses"):
        return 1 + 0.55 * math.cos(m - math.pi * 0.55)  # summer peak
    return 1 + 0.15 * math.cos(m - math.pi * 0.6)


def build_workbook(path: str | Path, n: int = 1500, seed: int = 7) -> Path:
    rnd = random.Random(seed)  # noqa: S311
    wb = Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(["Order ID", "Order Date", "Region", "Channel", "Category", "Product", "Units", "Unit Price", "Discount", "Revenue", "Cost", "Profit",
               "Customer Segment", "Customer ID", "Notes"])
    days = (END - START).days
    rows = 0
    while rows < n:
        d = START + timedelta(days=rnd.randrange(days + 1))
        cat = rnd.choice(list(PRODUCTS))
        if rnd.random() > min(1.0, season(d, cat) / 1.6):
            continue
        prod, price, margin = rnd.choice(PRODUCTS[cat])
        region = rnd.choices(list(REGIONS), weights=list(REGIONS.values()))[0]
        channel = rnd.choices(list(CHANNELS), weights=list(CHANNELS.values()))[0]
        units = max(1, int(rnd.gauss(2.2, 1.3)))
        disc = rnd.choice([0, 0, 0, 5, 10, 15, 20])
        revenue = round(units * price * (1 - disc / 100), 2)
        cost = round(units * price * (1 - margin) * (0.97 if channel == "Wholesale" else 1), 2)
        rows += 1
        ws.append([f"PR-{100000 + rows}", d, region, channel, cat, prod, units, price, f"{disc}%", revenue, cost, round(revenue - cost, 2),
                   rnd.choice(SEGMENTS) if rnd.random() > 0.04 else None, f"C{rnd.randrange(1, 650):05d}", rnd.choice(NOTES) or None])
    ws2 = wb.create_sheet("Targets")
    ws2.append(["Region", "Quarter", "Target Revenue"])
    for r, w in REGIONS.items():
        for q in ("2025-Q1", "2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2"):
            ws2.append([r, q, round(60000 * w + rnd.randrange(-4000, 4000), -2)])
    for col, width in zip("ABCDEFGHIJKLMNO", [11, 12, 12, 13, 13, 20, 7, 10, 9, 11, 10, 10, 16, 11, 30], strict=True):
        ws.column_dimensions[col].width = width
    for r in ws.iter_rows(min_row=2, min_col=2, max_col=2):
        r[0].number_format = "yyyy-mm-dd"
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb.save(p)
    return p
