"""Runs the SQL KPI queries against the practice ERP and writes results/sql-kpis.json.

    python -m ctb.kpis
"""
from __future__ import annotations

import json
import pathlib
import sqlite3
import tempfile

from .agent import wait_policy
from .erp import ERP
from .plant import Plant
from .service import ROOT

SQL = ROOT / "sql"
OUT = ROOT / "results" / "sql-kpis.json"


def queries():
    return sorted(p for p in SQL.glob("*.sql"))


def run(db: sqlite3.Connection):
    db.row_factory = sqlite3.Row
    out = {}
    for path in queries():
        rows = [dict(r) for r in db.execute(path.read_text(encoding="utf-8"))]
        out[path.name] = {"file": f"sql/{path.name}", "rows": len(rows), "result": rows}
    return out


def practice_plant(seed=27, days=120):
    """A plant run the wait-for-parts way, so shipped orders include late ones."""
    plant, policy = Plant(seed), wait_policy()
    for _ in range(days):
        plant.morning()
        plant.afternoon(policy(plant))
    plant.morning()
    return plant


def collect():
    plant = practice_plant()
    with tempfile.TemporaryDirectory() as tmp:
        erp = ERP(str(pathlib.Path(tmp) / "kpis.db"))
        try:
            erp.save("live", plant)
            payload = {
                "source": "practice ERP after 120 working days of wait-for-parts on seed 27",
                "reproduce": "python -m ctb.kpis",
                "plant": "live",
                "seed": plant.seed,
                "day": plant.day,
                "open_orders": len(plant.orders),
                "shipped_orders": len(plant.shipped),
                "queries": run(erp.db),
            }
        finally:
            erp.db.close()
    return payload


def main():
    payload = collect()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({sum(q['rows'] for q in payload['queries'].values())} rows across {len(payload['queries'])} queries)")
    for name, q in payload["queries"].items():
        print(f"  {name}: {q['rows']} rows")


if __name__ == "__main__":
    main()
