"""Writes docs/sample-orders.xlsx: one morning at the simulated plant, in the layout the Your data page reads.

    python -m ctb.sample
"""
from __future__ import annotations

import datetime as dt
import pathlib

from . import excel
from .agent import wait_policy
from .plant import PARTS, PRODUCTS, SUPPLIERS, Plant
from .yourdata import SETTINGS, SHEETS, workday

SEED, DAY, DATE = 6, 104, dt.date(2026, 10, 5)      # picked because all three kinds of fix come up and one order stays late
PATH = pathlib.Path(__file__).resolve().parent.parent / "docs" / "sample-orders.xlsx"
HELP = [
    "Every order, price and supplier in this file is made up.",
    "To plan your own orders, replace the rows on each sheet, save the file, and open it on the Your data page.",
    "Keep the sheet names and headings. The columns can be in any order, and extra columns are ignored.",
    "Common SAP headings, such as Material, Unrestricted and Basic finish date, are recognised too.", "",
    "Orders: open orders. Put yes or a date under Started once an order has been given its parts. Leave Build priority blank to build by due date.",
    "Parts: one row per part. On hand is what is free to use today. Distributor stocks it: yes if you can buy it quickly elsewhere.",
    "Purchase orders: what is still to arrive. Fill in the confirmed date only if the supplier has given you one. Leave the two quoted columns blank to use the fees under Settings.",
    "BOM: the parts in one finished unit. If a product contains a sub-assembly, list the sub-assembly’s parts directly.",
    "Suppliers: optional. How late each one has been on average, in working days, counting on-time deliveries as 0.",
    "Settings: your hours, fees and late charges. Change these first, because the advice depends on them.", "",
    "Days are Monday to Friday. Holidays aren’t known. All orders share one pool of assembly hours.",
]


def morning(seed=SEED, day=DAY):
    """A plant where nobody has dealt with the shortages yet."""
    usual, p = wait_policy(), Plant(seed)
    while p.day < day:
        p.morning()
        p.afternoon(usual(p))
    p.morning()
    return p


def workbook(p, today=DATE, cover=True):
    """Any morning at the simulated plant as a workbook. The tests use this to check that nothing is lost on the way."""
    date = lambda n: None if n is None else (dt.date.fromordinal((workday(today) + n - p.day) // 5 * 7 + (workday(today) + n - p.day) % 5 + 1), "date")
    heads = {w: [(h, "head") for h, _, _ in f.values() if h != "Lead time (calendar days)"] for w, (_, _, f) in SHEETS.items()}
    rank = {o.id: i for i, o in enumerate(p.waiting(), 1)}
    rows = {
        "orders": [[o.id, o.product, PRODUCTS[o.product].name, o.qty, date(o.due), o.hours_left, (o.value, "money"), o.late_rate, date(o.started), rank.get(o.id)] for o in p.orders],
        "parts": [[x.id, x.name, SUPPLIERS[x.supplier].name, p.stock[x.id], x.price, x.lead, "Yes" if x.spot else "No"] for x in PARTS.values()],
        "pos": [[x.id, x.part, x.qty, date(x.promised), date(x.known), "Yes" if x.kind == "normal" else "No", None, None] for x in p.pos],
        "bom": [[x.id, i, q] for x in PRODUCTS.values() for i, q in x.bom.items()],
        "suppliers": [[SUPPLIERS[s].name, round(sum(v[-30:]) / len(v[-30:]), 6) if v else 0, len(v)] for s, v in p.slips.items()],
    }
    widths = {"orders": [14, 12, 30, 10, 20, 12, 12, 12, 20, 10], "parts": [12, 26, 24, 10, 10, 14, 14], "pos": [16, 12, 12, 20, 20, 12, 12, 20], "bom": [12, 12, 14], "suppliers": [26, 14, 14]}
    given = {"date": today, "hours": p.cfg.hours_per_day, "crew": p.cfg.crew_hours, "rush_fixed": p.cfg.rush_fixed, "rush_share": p.cfg.rush_share, "spot_fixed": p.cfg.spot_fixed, "spot_premium": p.cfg.spot_premium, "spot_lead": p.cfg.spot_lead}
    style = lambda k: "input_date" if k == "date" else "input_percent" if "%" in SETTINGS[k][0] else "input"
    sheets = [(SHEETS[w][0], widths[w], [heads[w], *rows[w]]) for w in SHEETS]
    sheets.append(("Settings", [44, 20], [[("Setting", "head"), ("Value", "head")]] + [[label, (given.get(k, default), style(k))] for k, (label, _, default, *_) in SETTINGS.items()]))
    if cover:
        sheets.insert(0, ("Read me", [120], [[("Clear to Build: sample file", "title")], []] + [[(h, "wrap")] for h in HELP]))
    return excel.write(sheets)


if __name__ == "__main__":
    PATH.write_bytes(workbook(morning()))
    print(f"wrote {PATH} ({PATH.stat().st_size / 1024:.0f} KB)")
