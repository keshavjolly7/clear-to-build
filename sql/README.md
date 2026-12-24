# SQL KPI queries

These queries run against the practice SQLite ERP in `ctb/erp.py`. They use the same tables a planner would see. They do not read `sim_delivery`, which holds the simulated arrival dates.

| File | What it measures |
|---|---|
| `01_otif.sql` | On-time in-full for shipped work orders |
| `02_shortage_root_cause.sql` | Open orders exploded through the BOM, with the uncovered part |
| `03_abc_xyz.sql` | ABC by usage value, XYZ by weekly demand variation |
| `04_open_po_aging.sql` | Open purchase orders aged against the plant day |
| `05_supplier_lateness.sql` | How late each supplier has been on booked receipts |
| `06_inventory_vs_open_demand.sql` | Stock and open POs against open-order demand |

Run them with:

```
python -m ctb.kpis
```

That starts the practice plant, runs every query, and writes `results/sql-kpis.json`. The unit test `tests.test_all` also executes each file.
