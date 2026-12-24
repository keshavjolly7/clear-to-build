"""Writes docs/sample-datacenter.xlsx: a synthetic data-center long-lead equipment book.

Every site, supplier, price, lead time and date in this file is made up for the demo.
It uses the same sheets as the conveyor sample, so the Your data page can plan it.

    python -m ctb.datacenter
"""
from __future__ import annotations

import datetime as dt
import pathlib

from . import excel
from .yourdata import SETTINGS, SHEETS

DATE = dt.date(2026, 10, 5)
PATH = pathlib.Path(__file__).resolve().parent.parent / "docs" / "sample-datacenter.xlsx"
HELP = [
    "SYNTHETIC DATA. Every site, order, supplier, price, lead time and date in this file is made up.",
    "It is a practice book for a data-center hall fit-out, not a Clayco, McCarthy, Crusoe, Schneider, Eaton or Vertiv record.",
    "The Your data page reads it the same way as the conveyor sample: keep the sheet names and headings.",
    "",
    "The jobs are hall packages. The parts are long-lead equipment: switchgear, chillers, generators, UPS and busway.",
    "Lead times are in working days and run from about 10 to 36 weeks, which is the usual shape of this equipment, not a quote.",
    "Plan orders due within is set to 200 working days so those long-lead packages stay in the plan. The default of 30 would drop them.",
    "Most of this equipment is not stocked by a distributor. Rushing a purchase order is the paid fix; changing the install order is free.",
    "",
    "Days are Monday to Friday. Holidays aren’t known. All jobs share one pool of install hours.",
    "Check each change before you act on it. The 26% headline in the README comes from the simulated conveyor plants, not from this file.",
]

# part id, name, supplier, on hand, unit price, lead time (working days), distributor stocks it
PARTS = [
    ("SWG-15", "15 kV switchgear lineup", "Northline Switchgear", 0, 185000, 180, "No"),
    ("SWG-LV", "LV switchboard, 4000 A", "Northline Switchgear", 1, 42000, 90, "No"),
    ("CH-800", "Centrifugal chiller, 800 ton", "Harbor Thermal", 0, 310000, 140, "No"),
    ("CRAH-60", "CRAH unit, 60 kW", "Harbor Thermal", 4, 28000, 70, "No"),
    ("GEN-2M", "Diesel generator, 2 MW", "Ridgeway Power", 0, 450000, 120, "No"),
    ("ATS-2M", "Automatic transfer switch, 2 MW", "Ridgeway Power", 1, 38000, 70, "No"),
    ("UPS-1M", "UPS module, 1 MW", "Apex Critical Power", 0, 175000, 80, "No"),
    ("PDU-400", "PDU, 400 kVA", "Apex Critical Power", 2, 22000, 50, "Yes"),
    ("BUS-800", "Busway, 800 A (m)", "Conduit Busway", 24, 850, 60, "No"),
]

# product, description, install hours, package value, BOM
PRODUCTS = {
    "HALL-E": ("Electrical hall fit-out", 120, 980000, {"SWG-LV": 1, "UPS-1M": 2, "PDU-400": 4, "BUS-800": 40, "ATS-2M": 1}),
    "HALL-C": ("Cooling hall package", 160, 860000, {"CH-800": 2, "CRAH-60": 8}),
    "HALL-P": ("Backup power plant", 200, 1450000, {"GEN-2M": 2, "SWG-15": 1, "ATS-2M": 2}),
    "SITE-MV": ("Site MV backbone", 80, 520000, {"SWG-15": 2}),
}

# 24 hall packages across four buildings. Due dates sit inside the 200-working-day window.
ORDERS = [
    ("DC-A-E1", "HALL-E", 1, dt.date(2027, 1, 18), 120, 980000, 4900, None),
    ("DC-A-C1", "HALL-C", 1, dt.date(2027, 2, 8), 160, 860000, 4300, None),
    ("DC-A-P1", "HALL-P", 1, dt.date(2027, 3, 1), 200, 1450000, 7250, None),
    ("DC-A-MV", "SITE-MV", 1, dt.date(2027, 3, 22), 80, 520000, 2600, None),
    ("DC-B-E1", "HALL-E", 1, dt.date(2027, 2, 1), 120, 980000, 4900, None),
    ("DC-B-C1", "HALL-C", 1, dt.date(2027, 2, 22), 160, 860000, 4300, None),
    ("DC-B-P1", "HALL-P", 1, dt.date(2027, 3, 15), 200, 1450000, 7250, None),
    ("DC-B-MV", "SITE-MV", 1, dt.date(2027, 4, 5), 80, 520000, 2600, None),
    ("DC-C-E1", "HALL-E", 1, dt.date(2027, 2, 15), 120, 980000, 1960, None),
    ("DC-C-C1", "HALL-C", 1, dt.date(2027, 3, 8), 160, 860000, 1720, None),
    ("DC-C-P1", "HALL-P", 1, dt.date(2027, 3, 29), 200, 1450000, 2900, None),
    ("DC-C-E2", "HALL-E", 1, dt.date(2027, 4, 12), 96, 980000, 1960, None),
    ("DC-D-E1", "HALL-E", 1, dt.date(2027, 3, 1), 120, 980000, 4900, None),
    ("DC-D-C1", "HALL-C", 1, dt.date(2027, 3, 22), 160, 860000, 4300, None),
    ("DC-D-P1", "HALL-P", 1, dt.date(2027, 4, 19), 200, 1450000, 7250, None),
    ("DC-D-MV", "SITE-MV", 1, dt.date(2027, 4, 26), 80, 520000, 2600, None),
    ("DC-A-E2", "HALL-E", 1, dt.date(2027, 5, 10), 96, 980000, 1960, None),
    ("DC-B-C2", "HALL-C", 1, dt.date(2027, 5, 17), 128, 860000, 1720, None),
    ("DC-C-C2", "HALL-C", 1, dt.date(2027, 5, 24), 128, 860000, 1720, None),
    ("DC-D-E2", "HALL-E", 1, dt.date(2027, 6, 7), 96, 980000, 1960, None),
    ("DC-A-P2", "HALL-P", 1, dt.date(2027, 6, 14), 160, 1450000, 2900, None),
    ("DC-B-P2", "HALL-P", 1, dt.date(2027, 6, 21), 160, 1450000, 2900, None),
    ("DC-YARD", "SITE-MV", 1, dt.date(2026, 12, 14), 40, 520000, 2600, "Yes"),
    ("DC-CORE", "HALL-E", 1, dt.date(2026, 11, 30), 48, 980000, 4900, dt.date(2026, 9, 28)),
]

# purchase order, part, qty, promised, confirmed, can rush, rush fee, rush date
POS = [
    ("PO-SWG-01", "SWG-15", 2, dt.date(2027, 3, 8), dt.date(2027, 4, 5), "Yes", 42000, dt.date(2027, 2, 8)),
    ("PO-SWG-02", "SWG-15", 2, dt.date(2027, 4, 19), None, "Yes", 38000, dt.date(2027, 3, 8)),
    ("PO-SWG-03", "SWG-15", 1, dt.date(2027, 5, 17), None, "No", None, None),
    ("PO-LV-01", "SWG-LV", 2, dt.date(2026, 12, 21), dt.date(2027, 1, 11), "Yes", 8500, dt.date(2026, 12, 7)),
    ("PO-LV-02", "SWG-LV", 3, dt.date(2027, 2, 15), None, "Yes", 9000, None),
    ("PO-CH-01", "CH-800", 2, dt.date(2027, 1, 25), dt.date(2027, 2, 22), "Yes", 28000, dt.date(2027, 1, 11)),
    ("PO-CH-02", "CH-800", 4, dt.date(2027, 3, 15), None, "Yes", 32000, dt.date(2027, 2, 1)),
    ("PO-CH-03", "CH-800", 2, dt.date(2027, 5, 3), None, "No", None, None),
    ("PO-CRAH-01", "CRAH-60", 16, dt.date(2026, 12, 7), dt.date(2026, 12, 21), "Yes", 4500, None),
    ("PO-CRAH-02", "CRAH-60", 16, dt.date(2027, 2, 1), None, "Yes", 4800, None),
    ("PO-GEN-01", "GEN-2M", 2, dt.date(2027, 2, 8), dt.date(2027, 3, 8), "Yes", 55000, dt.date(2027, 1, 18)),
    ("PO-GEN-02", "GEN-2M", 4, dt.date(2027, 4, 5), None, "Yes", 60000, dt.date(2027, 2, 22)),
    ("PO-GEN-03", "GEN-2M", 2, dt.date(2027, 6, 1), None, "No", None, None),
    ("PO-ATS-01", "ATS-2M", 4, dt.date(2026, 12, 14), None, "Yes", 3500, None),
    ("PO-ATS-02", "ATS-2M", 6, dt.date(2027, 2, 22), dt.date(2027, 3, 8), "Yes", 4000, None),
    ("PO-UPS-01", "UPS-1M", 4, dt.date(2026, 12, 28), dt.date(2027, 1, 25), "Yes", 18000, dt.date(2026, 12, 14)),
    ("PO-UPS-02", "UPS-1M", 6, dt.date(2027, 2, 22), None, "Yes", 20000, dt.date(2027, 1, 18)),
    ("PO-UPS-03", "UPS-1M", 4, dt.date(2027, 4, 12), None, "No", None, None),
    ("PO-PDU-01", "PDU-400", 8, dt.date(2026, 11, 23), None, "Yes", 2200, None),
    ("PO-PDU-02", "PDU-400", 12, dt.date(2027, 1, 18), dt.date(2027, 2, 1), "Yes", 2400, None),
    ("PO-BUS-01", "BUS-800", 80, dt.date(2026, 12, 7), None, "Yes", 3000, None),
    ("PO-BUS-02", "BUS-800", 120, dt.date(2027, 1, 25), dt.date(2027, 2, 15), "Yes", 3500, None),
    ("PO-BUS-03", "BUS-800", 80, dt.date(2027, 3, 22), None, "No", None, None),
    ("PO-LV-03", "SWG-LV", 2, dt.date(2027, 4, 26), None, "Yes", 7500, None),
]

SUPPLIERS = [
    ("Northline Switchgear", 6.5, 18),
    ("Harbor Thermal", 8.0, 14),
    ("Ridgeway Power", 7.0, 16),
    ("Apex Critical Power", 4.5, 22),
    ("Conduit Busway", 3.0, 20),
]

SETTINGS_GIVEN = {
    "date": DATE,
    "hours": 64,
    "crew": 24,
    "window": 200,
    "rush_fixed": 15000,
    "rush_share": 0.04,
    "rush_cut": 0.50,
    "spot_fixed": 2500,
    "spot_premium": 0.25,
    "spot_lead": 10,
    "late_share": 0.005,
    "min_gain": 5000,
}


def workbook():
    heads = {w: [(h, "head") for h, _, _ in f.values() if h != "Lead time (calendar days)"] for w, (_, _, f) in SHEETS.items()}
    date = lambda d: None if d is None else (d, "date")
    money = lambda n: None if n is None else (n, "money")
    rows = {
        "orders": [[oid, prod, PRODUCTS[prod][0], qty, date(due), hours, money(value), late, date(started) if isinstance(started, dt.date) else started, None]
                   for oid, prod, qty, due, hours, value, late, started in ORDERS],
        "parts": [list(p) for p in PARTS],
        "pos": [[pid, part, qty, date(promised), date(known), rush, money(fee), date(fast)] for pid, part, qty, promised, known, rush, fee, fast in POS],
        "bom": [[prod, part, qty] for prod, (_, _, _, bom) in PRODUCTS.items() for part, qty in bom.items()],
        "suppliers": [list(s) for s in SUPPLIERS],
    }
    widths = {"orders": [14, 12, 28, 10, 20, 12, 14, 14, 20, 10], "parts": [12, 32, 24, 10, 12, 16, 16],
              "pos": [14, 12, 12, 20, 22, 12, 14, 20], "bom": [12, 12, 16], "suppliers": [24, 16, 16]}
    style = lambda k: "input_date" if k == "date" else "input_percent" if "%" in SETTINGS[k][0] else "input"
    sheets = [(SHEETS[w][0], widths[w], [heads[w], *rows[w]]) for w in SHEETS]
    sheets.append(("Settings", [44, 20], [[("Setting", "head"), ("Value", "head")]]
                   + [[label, (SETTINGS_GIVEN.get(k, default), style(k))] for k, (label, _, default, *_) in SETTINGS.items()]))
    sheets.insert(0, ("Read me", [120], [[("Clear to Build: synthetic data-center sample", "title")], []] + [[(h, "wrap")] for h in HELP]))
    return excel.write(sheets)


if __name__ == "__main__":
    PATH.write_bytes(workbook())
    print(f"wrote {PATH} ({PATH.stat().st_size / 1024:.0f} KB)")
