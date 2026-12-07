"""The practice ERP: a SQLite database whose tables and columns follow ERPNext's documents.

The simulated suppliers' real delivery dates are kept apart in `sim_delivery`. A real ERP has no such table,
and neither the agent nor the assistant reads it.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict

from .plant import PARTS, PO, PRODUCTS, SUPPLIERS, Config, Order, Plant

SCHEMA = """
create table if not exists supplier(name text primary key, supplier_name text);
create table if not exists item(item_code text primary key, item_name text, default_supplier text, standard_rate real, lead_time_days int, distributor_stock int, is_product int);
create table if not exists bom_item(parent text, item_code text, qty real, primary key(parent, item_code));
create table if not exists bin(plant text, item_code text, actual_qty real, primary key(plant, item_code));
create table if not exists work_order(plant text, name text, production_item text, qty int, creation_day int, expected_delivery_day int, order_value real, late_charge_per_day real, actual_start_day int, actual_end_day int, hours_left real, build_priority int, primary key(plant, name));
create table if not exists purchase_order(plant text, name text, supplier text, item_code text, qty int, transaction_day int, schedule_day int, confirmed_day int, order_type text, status text, primary key(plant, name));
create table if not exists purchase_receipt(plant text, supplier text, seq int, days_late int, primary key(plant, supplier, seq));
create table if not exists sim_delivery(plant text, purchase_order text, arrives_day int, primary key(plant, purchase_order));
create table if not exists plant_state(plant text primary key, body text);
create table if not exists decision_log(id integer primary key, day int, title text, cost real, avoids real, reason text, source text, outcome text);
create table if not exists day_log(day int primary key, body text);
create table if not exists timed_test(id integer primary key, case_no int, seconds real, body text);
create table if not exists kv(k text primary key, v text);
"""


class ERP:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        with self.db:
            self.db.executemany("insert or replace into supplier values(?,?)", [(s.id, s.name) for s in SUPPLIERS.values()])
            self.db.executemany("insert or replace into item values(?,?,?,?,?,?,?)",
                                [(p.id, p.name, p.supplier, p.price, p.lead, int(p.spot), 0) for p in PARTS.values()]
                                + [(p.id, p.name, None, p.price, None, 0, 1) for p in PRODUCTS.values()])
            self.db.executemany("insert or replace into bom_item values(?,?,?)", [(p.id, i, q) for p in PRODUCTS.values() for i, q in p.bom.items()])

    def get(self, k, default=None):
        r = self.db.execute("select v from kv where k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, k, v):
        with self.db:
            self.db.execute("insert or replace into kv values(?,?)", (k, json.dumps(v)))

    def clear(self):
        with self.db:
            for t in ("bin", "work_order", "purchase_order", "purchase_receipt", "sim_delivery", "plant_state", "decision_log", "day_log", "kv"):
                self.db.execute(f"delete from {t}")

    def save(self, name, p: Plant):
        with self.db:
            for t in ("bin", "work_order", "purchase_order", "purchase_receipt", "sim_delivery"):
                self.db.execute(f"delete from {t} where plant=?", (name,))
            self.db.executemany("insert into bin values(?,?,?)", [(name, k, v) for k, v in p.stock.items()])
            rank = {o: i for i, o in enumerate(p.sequence)}
            self.db.executemany("insert into work_order values(?,?,?,?,?,?,?,?,?,?,?,?)",
                                [(name, o.id, o.product, o.qty, o.placed, o.due, o.value, o.late_rate, o.started, o.finished, o.hours_left, rank.get(o.id)) for o in p.orders + p.shipped])
            self.db.executemany("insert into purchase_order values(?,?,?,?,?,?,?,?,?,?)",
                                [(name, x.id, PARTS[x.part].supplier, x.part, x.qty, x.placed, x.promised, x.known, x.kind, "To Receive") for x in p.pos])
            self.db.executemany("insert into sim_delivery values(?,?,?)", [(name, x.id, x.arrives) for x in p.pos])
            self.db.executemany("insert into purchase_receipt values(?,?,?,?)", [(name, s, i, d) for s, v in p.slips.items() for i, d in enumerate(v)])
            body = {"seed": p.seed, "day": p.day, "cost": p.cost, "actions": p.actions, "counter": p.counter, "cfg": asdict(p.cfg)}
            self.db.execute("insert or replace into plant_state values(?,?)", (name, json.dumps(body)))

    def load(self, name):
        row = self.db.execute("select body from plant_state where plant=?", (name,)).fetchone()
        if not row:
            return None
        b, q = json.loads(row[0]), lambda t, order="": self.db.execute(f"select * from {t} where plant=? {order}", (name,)).fetchall()
        cfg = Config(**{k: tuple(v) if isinstance(v, list) else v for k, v in b["cfg"].items()})
        arrives = {r["purchase_order"]: r["arrives_day"] for r in q("sim_delivery")}
        p = Plant(b["seed"], cfg, b["day"], {r["item_code"]: int(r["actual_qty"]) for r in q("bin")})
        p.pos = [PO(r["name"], r["item_code"], r["qty"], r["transaction_day"], r["schedule_day"], arrives[r["name"]], r["confirmed_day"], r["order_type"]) for r in q("purchase_order", "order by rowid")]
        rows = q("work_order", "order by rowid")
        made = [Order(r["name"], r["production_item"], r["qty"], r["creation_day"], r["expected_delivery_day"], r["order_value"], r["late_charge_per_day"], r["actual_start_day"], r["actual_end_day"], r["hours_left"]) for r in rows]
        p.orders, p.shipped = [o for o in made if o.finished is None], [o for o in made if o.finished is not None]
        p.sequence = [r["name"] for r in sorted((r for r in rows if r["build_priority"] is not None), key=lambda r: r["build_priority"])]
        p.slips = {s: [] for s in SUPPLIERS}
        for r in q("purchase_receipt", "order by supplier, seq"):
            p.slips[r["supplier"]].append(r["days_late"])
        p.cost, p.actions, p.counter = b["cost"], b["actions"], b["counter"]
        return p
