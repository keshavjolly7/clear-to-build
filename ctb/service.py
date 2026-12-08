"""Runs the live plant, its twin under usual practice, the approvals and the timed test."""
from __future__ import annotations

import json
import pathlib
import threading
import time

from .agent import (Decision, Projection, apply_plan, execute, expected_arrival, expected_slip, label, plan,
                    rush_policy, shortage_lines, title)
from .erp import ERP
from .plant import PARTS, PRODUCTS, SUPPLIERS, Plant

ROOT = pathlib.Path(__file__).resolve().parent.parent
USUAL = (15,)                  # usual practice as tuned in the benchmark: rush shortages on orders due within 15 days
WARMUP = 60                    # both plants run the usual way this long, then until the first morning a fix would cost money
CASES = ((7003, 78), (7011, 92), (7018, 85), (7024, 101), (7030, 74))   # frozen mornings for the timed test
TEST_DAYS = 30


SEED = 27                      # the plant whose 8-week saving is closest to the middle of 100 (python -m ctb.demo --pick)


def week_start(day):
    return day - day % 5


class Service:
    def __init__(self, path=None, seed=SEED):
        self.lock = threading.RLock()
        self.erp = ERP(str(path or ROOT / "plant.db"))
        self.live, self.twin = self.erp.load("live"), self.erp.load("twin")
        if not self.live or not self.twin:
            self.restart(seed)

    # ------------------------------------------------------------ days
    def restart(self, seed=SEED):
        with self.lock:
            usual, p = rush_policy(*USUAL), Plant(seed)
            for _ in range(WARMUP):
                p.morning()
                p.afternoon(usual(p))
            p.morning()
            while not any(d.cost for d in plan(p)[0]) and p.day < WARMUP + 60:
                p.afternoon(usual(p))
                p.morning()
            p.cost = dict.fromkeys(p.cost, 0.0)
            p.actions = 0
            self.erp.clear()
            self.erp.put("start", p.day)
            self.live, self.twin = p, p.clone()
            self._save({"blocked": [], "ideas": []})

    def _save(self, flags=None):
        self.erp.save("live", self.live)
        self.erp.save("twin", self.twin)
        if flags is not None:
            self.erp.put("flags", flags)

    @property
    def flags(self):
        return self.erp.get("flags", {"blocked": [], "ideas": []})

    def next_day(self):
        with self.lock:
            p, day, spent = self.live, self.live.day, dict(self.live.cost)
            shipped, open_ids = len(p.shipped), [d["title"] for d in self.decisions()]
            for t in open_ids:
                self._log(day, t, 0, 0, "", "agent", "Left open")
            p.afternoon()
            out = p.shipped[shipped:]
            late = p.cost["late"] - spent["late"]
            self.twin.afternoon(rush_policy(*USUAL)(self.twin))
            self.erp.db.execute("insert or replace into day_log values(?,?)", (day, json.dumps({
                "shipped": [o.id for o in out], "shipped_late": [o.id for o in out if o.finished > o.due], "late_cost": late,
                "live_total": p.total(), "twin_total": self.twin.total()})))
            self.erp.db.commit()
            p.morning()
            self.twin.morning()
            self._save({"blocked": [], "ideas": []})

    # ------------------------------------------------------------ decisions
    def _plan(self):
        return plan(self.live, blocked=frozenset(self.flags["blocked"]))

    def decisions(self):
        with self.lock:
            rows = [self._row(f"a{i}", d, "agent") for i, d in enumerate(self._plan()[0])]
            return rows + [self._row(f"i{i}", self._decision(x), "assistant") for i, x in enumerate(self.flags["ideas"])]

    def _row(self, key, d, source):
        return {"id": key, "kind": d.kind, "title": title(self.live, d), "cost": d.cost, "avoids": round(d.avoids, 2), "reason": d.reason,
                "helps": [{**h, "before": label(h["before"]), "after": label(h["after"]), "due": label(h["due"]), "sooner": h["before"] - h["after"]} for h in d.helps], "source": source}

    @staticmethod
    def _decision(x):
        return Decision(x["kind"], x["cost"], x["avoids"], [tuple(s) for s in x["steps"]], x["helps"], x["reason"])

    def _find(self, key):
        return self._plan()[0][int(key[1:])] if key[0] == "a" else self._decision(self.flags["ideas"][int(key[1:])])

    def _log(self, day, what, cost, avoids, reason, source, outcome):
        with self.erp.db:
            self.erp.db.execute("insert into decision_log(day,title,cost,avoids,reason,source,outcome) values(?,?,?,?,?,?,?)", (day, what, cost, avoids, reason, source, outcome))

    def decide(self, key, approve, expect):
        """Approve or turn down one decision. `expect` is the title the person saw, so a stale click does nothing."""
        with self.lock:
            try:
                d = self._find(key)
                what = title(self.live, d)
            except (IndexError, ValueError, StopIteration):
                raise ValueError("That decision is no longer open. The list has been refreshed.") from None
            if what != expect:
                raise ValueError("The plan has changed since you opened it. The list has been refreshed.")
            flags = self.flags
            if approve:
                execute(self.live, d)
            elif key[0] == "a":
                flags["blocked"] += ["sequence" if s[0] == "sequence" else s[1] for s in d.steps]
            # ideas were priced against the plan as it stood, so they lapse when it changes
            flags["ideas"] = [] if approve else [x for i, x in enumerate(flags["ideas"]) if f"i{i}" != key]
            self._log(self.live.day, what, d.cost, d.avoids, d.reason, "agent" if key[0] == "a" else "assistant", "Approved" if approve else "Turned down")
            self._save(flags)

    def approve_all(self):
        with self.lock:
            for _ in range(20):
                rows = [r for r in self.decisions() if r["source"] == "agent"]
                if not rows:
                    return
                self.decide(rows[0]["id"], True, rows[0]["title"])

    # ------------------------------------------------------------ what the screen shows
    def state(self):
        with self.lock:
            p = self.live
            _, (cost0, before), (cost1, after) = self._plan()
            start, start_day = week_start(p.day), self.erp.get("start", WARMUP)
            logs = {r["day"]: json.loads(r["body"]) for r in self.erp.db.execute("select * from day_log")}
            made = self.erp.db.execute("select * from decision_log order by id").fetchall()
            week = []
            for d in range(start, start + 5):
                row = {"day": d, "label": label(d), "status": "past" if d < p.day else "today" if d == p.day else "later"}
                if d < start_day:
                    row["status"] = "before"
                if d in logs:
                    row.update(logs[d])
                row["decisions"] = [dict(m) for m in made if m["day"] == d]
                week.append(row)
            return {"day": p.day, "label": label(p.day), "week_no": p.day // 5 + 1, "week": week, "decisions": self.decisions(),
                    "projected": {"before": cost0, "after": cost1}, "orders": self._orders(before, after),
                    "lines": shortage_lines(p), "open": len(p.orders),
                    "score": {"days": p.day - start_day, "since": label(start_day), "live": {**p.cost, "total": p.total()}, "twin": {**self.twin.cost, "total": self.twin.total()},
                              "on_time": self._on_time(p, start_day), "twin_on_time": self._on_time(self.twin, start_day)},
                    "history": [{"day": label(d), "live": v["live_total"], "twin": v["twin_total"]} for d, v in sorted(logs.items())]}

    @staticmethod
    def _on_time(p, since):
        done = [o for o in p.shipped if o.finished >= since]
        return {"shipped": len(done), "on_time": sum(o.finished <= o.due for o in done)}

    def _orders(self, before, after):
        rows = []
        for o in self.live.orders:
            fin0, _, parts0 = before[o.id]
            fin1 = after[o.id][0]
            block = max(parts0, key=parts0.get) if parts0 else None
            rows.append({"id": o.id, "product": PRODUCTS[o.product].name, "qty": o.qty, "value": o.value, "due": label(o.due), "due_day": o.due,
                         "late_rate": o.late_rate, "before": label(fin0), "after": label(fin1), "late_before": max(0, fin0 - o.due), "late_after": max(0, fin1 - o.due),
                         "building": o.started is not None, "waiting_for": PARTS[block].name if block else None, "part_day": label(parts0[block]) if block else None})
        return sorted(rows, key=lambda r: (-r["late_before"] * r["late_rate"], -r["late_after"], r["due_day"], r["id"]))

    # ------------------------------------------------------------ look-ups for the assistant (nothing here changes the plant)
    def summary(self):
        s = self.state()
        return {"today": s["label"], "open_orders": s["open"], "projected_late_cost_if_nothing_is_done": round(s["projected"]["before"], 2),
                "projected_late_cost_with_recommended_decisions": round(s["projected"]["after"], 2),
                "recommended_decisions": [{k: d[k] for k in ("title", "cost", "avoids", "reason")} for d in s["decisions"]],
                "late_orders": [{k: o[k] for k in ("id", "product", "qty", "due", "before", "late_before", "after", "late_after", "late_rate", "waiting_for", "part_day")} for o in s["orders"] if o["late_before"] or o["late_after"]]}

    def order_details(self, order_id):
        with self.lock:
            p, o = self.live, self.live.order(order_id)
            if not o:
                raise ValueError(f"No open order called {order_id}")
            fin, kit, parts = Projection(p).run([x.id for x in p.waiting()])[1][o.id]
            return {"id": o.id, "product": PRODUCTS[o.product].name, "qty": o.qty, "value": o.value, "due": label(o.due), "late_charge_per_day": o.late_rate,
                    "status": "being built" if o.started is not None else "waiting to start", "assembly_hours_left": o.hours_left, "projected_finish": label(fin), "projected_days_late": max(0, fin - o.due),
                    "parts": [{"part": i, "name": PARTS[i].name, "needed": q, "in_stock": p.stock[i], "projected_available": label(parts[i]) if i in parts else "now"} for i, q in o.needs.items()] if o.started is None else []}

    def part_details(self, part_id):
        with self.lock:
            p = self.live
            if part_id not in PARTS:
                raise ValueError(f"No part called {part_id}. Parts: {', '.join(PARTS)}")
            part = PARTS[part_id]
            return {"part": part.id, "name": part.name, "supplier": SUPPLIERS[part.supplier].name, "price": part.price, "lead_time_days": part.lead, "in_stock": p.stock[part.id],
                    "distributor_can_supply": part.spot,
                    "purchase_orders": [{"id": x.id, "qty": x.qty, "promised": label(x.promised), "supplier_confirmed": label(x.known) if x.known is not None else None, "expected": label(expected_arrival(p, x)),
                                         "already_rushed": x.kind != "normal", **({"rush_fee": p.rush_cost(x), "arrives_if_rushed": label(p.rush_day(x))} if x.kind == "normal" else {})} for x in p.pos if x.part == part.id],
                    "orders_waiting_for_it": [{"id": o.id, "needs": o.needs[part.id], "due": label(o.due)} for o in p.waiting() if part.id in o.needs]}

    def supplier_history(self):
        with self.lock:
            p = self.live
            return [{"supplier": s.name, "deliveries_seen": len(v), "late": sum(x > 0 for x in v), "average_days_late_when_late": round(sum(v) / max(1, sum(x > 0 for x in v)), 1),
                     "days_late_the_agent_allows_for": round(expected_slip(p, s.id), 1), "supplies": [x.id for x in PARTS.values() if x.supplier == s.id]}
                    for s in SUPPLIERS.values() for v in [p.slips[s.id]]]

    def _steps(self, rush, buy):
        p, steps = self.live, []
        for po_id in rush or []:
            po = next((x for x in p.pos if x.id == po_id), None)
            if not po:
                raise ValueError(f"No open purchase order called {po_id}")
            if po.kind != "normal":
                raise ValueError(f"{po_id} has already been rushed or bought at short notice")
            steps.append(("rush", po_id))
        for b in buy or []:
            if b["part"] not in PARTS or not PARTS[b["part"]].spot:
                raise ValueError(f"No distributor supplies {b['part']}")
            if not isinstance(b["qty"], int) or not 1 <= b["qty"] <= 500:
                raise ValueError("Quantity must be a whole number from 1 to 500")
            steps.append(("spot", b["part"], b["qty"]))
        if not steps or len({s[1] for s in steps}) != len(steps):
            raise ValueError("Name at least one purchase order to rush or part to buy, each once")
        return steps

    def test_fix(self, rush=None, buy=None):
        """Price an idea and project its effect, without doing it."""
        with self.lock:
            p, steps = self.live, self._steps(rush, buy)
            price = sum(p.rush_cost(next(x for x in p.pos if x.id == s[1])) if s[0] == "rush" else p.spot_cost(s[1], s[2]) for s in steps)
            proj, seq = Projection(p), [o.id for o in p.waiting()]
            c0, before = proj.run(seq)
            c1, after = proj.run(seq, proj.supply(*apply_plan(steps, p, {}, [])))
            helps = [{"order": o.id, "before": before[o.id][0], "after": after[o.id][0], "due": o.due} for o in p.orders if before[o.id][0] != after[o.id][0]]
            mine = {s[1] if s[0] == "spot" else next(x for x in p.pos if x.id == s[1]).part for s in steps}
            held = {i: max(parts, key=parts.get) for i, (fin, _, parts) in before.items() if parts and fin > p.order(i).due}      # late order -> the part it waits for longest
            hit = [i for i, part in held.items() if part in mine]
            if hit:
                reason = f"Late orders held up by these parts: {', '.join(hit)}."
            else:
                reason = "No late order is held up by these parts." + "".join(f" {i} is waiting for {PARTS[part].name}." for i, part in held.items())
            return {"reason": reason, "cost": price, "late_cost_avoided": round(c0 - c1, 2), "net_gain": round(c0 - c1 - price, 2), "worth_it": c0 - c1 > price, "orders_changed": helps, "_steps": steps}

    def propose_fix(self, why, rush=None, buy=None):
        """Put an idea on the approval list. A person still has to approve it."""
        with self.lock:
            r = self.test_fix(rush, buy)
            flags = self.flags
            if len(flags["ideas"]) >= 3:
                raise ValueError("Three ideas are already waiting for a decision")
            if any([tuple(x) for x in i["steps"]] == r["_steps"] for i in flags["ideas"]):
                raise ValueError("That idea is already on the approval list")
            d = Decision(r["_steps"][0][0], r["cost"], r["late_cost_avoided"], r["_steps"], r["orders_changed"])
            flags["ideas"].append({"kind": d.kind, "cost": d.cost, "avoids": d.avoids, "steps": d.steps, "helps": d.helps, "reason": why[:400]})
            self.erp.put("flags", flags)
            return {"status": "waiting for a person to approve", "title": title(self.live, d), "cost": r["cost"], "late_cost_avoided": r["late_cost_avoided"]}

    # ------------------------------------------------------------ the timed test: a person against the same morning
    @staticmethod
    def _case(no):
        seed, day = CASES[no]
        usual, p = rush_policy(20, trusting=True), Plant(seed)       # a planner who trusted promised dates leaves more to sort out
        while p.day < day:
            p.morning()
            p.afternoon(usual(p))
        p.morning()
        p.sequence.sort(key=lambda o: (p.order(o).due, o))
        p.cost = dict.fromkeys(p.cost, 0.0)
        return p

    def case(self, no):
        p = self._case(no)
        free, orders, short = dict(p.stock), [], set()
        for o in p.waiting():
            missing = []
            for i, q in o.needs.items():
                if free[i] < q:
                    missing.append({"part": i, "name": PARTS[i].name, "short": q - free[i]})
                    short.add(i)
                free[i] = max(0, free[i] - q)
            orders.append({"id": o.id, "product": PRODUCTS[o.product].name, "qty": o.qty, "hours": o.hours_left, "due": label(o.due), "days_left": o.due - p.day, "late_rate": o.late_rate, "missing": missing})
        pos = [{"id": x.id, "part": x.part, "name": PARTS[x.part].name, "qty": x.qty, "date": label(x.known if x.known is not None else x.promised), "confirmed": x.known is not None,
                "late": sum(d > 0 for d in p.slips[PARTS[x.part].supplier]), "seen": len(p.slips[PARTS[x.part].supplier]), "days_late": round(sum(p.slips[PARTS[x.part].supplier]) / max(1, sum(d > 0 for d in p.slips[PARTS[x.part].supplier])), 1),
                "fee": p.rush_cost(x), "rushed": label(p.rush_day(x))} for x in p.pos if x.part in short and x.kind == "normal"]
        buy = [{"part": i, "name": PARTS[i].name, "fixed": p.cfg.spot_fixed, "each": round(p.cfg.spot_premium * PARTS[i].price, 2), "date": label(p.day + p.cfg.spot_lead), "short": max(m["short"] for o in orders for m in o["missing"] if m["part"] == i)}
               for i in sorted(short) if PARTS[i].spot]
        return {"case": no, "of": len(CASES), "today": label(p.day), "hours_per_day": p.cfg.hours_per_day, "crew_hours": p.cfg.crew_hours, "orders": orders, "pos": pos, "buy": buy}

    @staticmethod
    def _play_out(p):
        """Let the plan run against the suppliers' real deliveries with nobody stepping in again."""
        for i in range(TEST_DAYS):
            if i:
                p.morning()
            p.afternoon()
        return {**{k: round(v, 2) for k, v in p.cost.items()}, "total": round(p.total(), 2)}

    def submit(self, no, seconds, rush, buy, first):
        base = self._case(no)
        mine, agent, nothing = base.clone(), base.clone(), base.clone()
        ids = {x.id for x in mine.pos if x.kind == "normal"}
        if not set(rush) <= ids or len(set(rush)) != len(rush):
            raise ValueError("Unknown purchase order")
        for x in rush:
            mine.rush(x)
        for b in buy:
            mine.spot(b["part"], int(b["qty"]))
        first = [i for i in first if i in mine.sequence]
        mine.sequence = first + [i for i in mine.sequence if i not in first]
        t = time.perf_counter()
        found = plan(agent)[0]
        took = time.perf_counter() - t
        titles = [title(agent, d) for d in found]
        for d in found:
            execute(agent, d)
        out = {"you": self._play_out(mine), "agent": self._play_out(agent), "nothing": self._play_out(nothing), "agent_seconds": round(took, 3), "agent_plan": titles}
        with self.lock, self.erp.db:
            self.erp.db.execute("insert into timed_test(case_no,seconds,body) values(?,?,?)", (no, float(seconds), json.dumps(out)))
        return {**out, "seconds": round(float(seconds), 1)}

    def timed_results(self):
        return [{"case": r["case_no"] + 1, "seconds": r["seconds"], **json.loads(r["body"])} for r in self.erp.db.execute("select * from timed_test order by id")]
