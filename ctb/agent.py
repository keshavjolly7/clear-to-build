"""The deterministic planner: which orders will be late, why, and which fix is worth its price.

This is greedy local search, not a learned policy. The chat in assistant.py can explain a plan; it does not choose one.

Each morning it
  1. projects a finish date for every open order from stock, purchase orders and assembly hours,
  2. looks for a better build sequence, which costs nothing,
  3. prices every fix for the orders still late, and keeps a fix only if it avoids clearly more than it costs.

It sees what a planner sees: promised dates, dates suppliers have confirmed, and how late each supplier has
been before. It never reads a purchase order's hidden arrival date.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .plant import PRODUCTS, Plant, label


@dataclass
class Settings:
    margin: float = 1.0       # a fix must avoid at least this many times what it costs (chosen by benchmark.tune)
    min_gain: float = 100.0   # dollars; smaller gains are not worth a planner's attention
    max_fixes: int = 6        # per morning
    resequence: bool = True   # may it change the build order?


@dataclass
class Decision:
    kind: str                 # rush | spot | sequence
    cost: float
    avoids: float             # projected late cost avoided
    steps: list               # [("rush", po_id) | ("spot", part, qty) | ("sequence", [ids])]
    helps: list = field(default_factory=list)   # [{order, before, after, due}]
    reason: str = ""


def expected_slip(plant: Plant, supplier: str) -> float:
    """Average days late so far, pulled toward one day until there is enough history."""
    seen = plant.slips[supplier][-30:]
    return (sum(seen) + 3 * 1.0) / (len(seen) + 3)


def expected_arrival(plant: Plant, po) -> int:
    if po.known is not None:
        return po.known
    return max(plant.day + 1, po.promised + round(expected_slip(plant, plant.parts[po.part].supplier)))


class Projection:
    """Projected kit and finish dates for a build sequence and a set of extra or moved deliveries."""

    def __init__(self, plant: Plant):
        self.plant, self.day = plant, plant.day
        self.arrivals = {p: [] for p in plant.parts}
        for po in plant.pos:
            self.arrivals[po.part].append((expected_arrival(plant, po), po.qty, po.id))
        self.fresh = {i: plant.day + p.lead + round(expected_slip(plant, p.supplier)) for i, p in plant.parts.items()}
        self.waiting = {o.id: o for o in plant.orders if o.started is None}
        self.needs = {k: list(o.needs.items()) for k, o in self.waiting.items()}
        self.building = sorted((o for o in plant.orders if o.started is not None), key=lambda o: (o.started, o.due, o.id))

    def supply(self, moved=None, extra=()):
        """Cumulative supply by part: [(day, total available)]."""
        moved, out = moved or {}, {}
        for p, rows in self.arrivals.items():
            rows = [(moved.get(i, d), q) for d, q, i in rows] + [(d, q) for part, d, q in extra if part == p]
            total, acc = self.plant.stock[p], [(self.day, self.plant.stock[p])]
            for d, q in sorted(rows):
                total += q
                acc.append((d, total))
            out[p] = acc
        return out

    def run(self, sequence, supply=None):
        """Returns (late cost, {order: (finish day, kit day, {part: day})})."""
        supply = supply or self.supply()
        used, kits = dict.fromkeys(self.plant.parts, 0), []
        for rank, oid in enumerate(sequence):
            kit, parts = self.day, {}
            for p, q in self.needs[oid]:
                used[p] += q
                when = next((d for d, total in supply[p] if total >= used[p]), self.fresh[p])
                if when > self.day:
                    parts[p] = when
                    kit = max(kit, when)
            kits.append((kit, rank, oid, parts))
        cfg, free, cost, out = self.plant.cfg, {}, 0.0, {}

        def build(start, hours):
            d = start
            while hours > 1e-9 and d < self.day + self.plant.horizon:
                left = free.get(d, cfg.hours_per_day)
                work = min(left, cfg.crew_hours, hours)
                free[d] = left - work
                hours -= work
                d += 1
            return d - 1

        for o in self.building:
            fin = build(self.day, o.hours_left)
            cost += max(0, fin - o.due) * o.late_rate
            out[o.id] = (fin, o.started, {})
        for kit, _, oid, parts in sorted(kits, key=lambda k: k[:2]):
            o = self.waiting[oid]
            fin = build(kit, o.hours_left)
            cost += max(0, fin - o.due) * o.late_rate
            out[oid] = (fin, kit, parts)
        return cost, out


def build_days(plant, o):
    return max(1, math.ceil(o.hours_left / plant.cfg.crew_hours))


def urgency(plant, o):
    """Sorts orders that are costly to ship late, quick to build and close to their due date to the front."""
    return -o.late_rate / o.hours_left * math.exp(-max(0, o.due - plant.day - build_days(plant, o)) / 6)


def better_sequence(plant, proj, current, supply):
    """Start from the best of three simple orderings, then move late orders earlier while that helps."""
    w = proj.waiting
    starts = [current,
              sorted(current, key=lambda i: (w[i].due, i)),
              sorted(current, key=lambda i: (urgency(plant, w[i]), i))]
    best, (cost, out) = min(((s, proj.run(s, supply)) for s in starts), key=lambda x: x[1][0])
    for _ in range(4):
        found = None
        for oid in [i for i in best if out[i][0] > w[i].due]:
            at = best.index(oid)
            rest = best[:at] + best[at + 1:]
            for to in {0, at // 2, at - 1, at + 1, len(rest)} - {at, -1}:
                trial = rest[:to] + [oid] + rest[to:]
                c, o = proj.run(trial, supply)
                if c < cost - 1e-6:
                    cost, found, out_new = c, trial, o
        if not found:
            break
        best, out = found, out_new
    return best, cost, out


def fixes_for(plant, proj, oid, out, sequence, moved, extra):
    """Ways to get one late order its missing parts sooner: one part at a time, and all of them together."""
    o, (_, _, parts) = proj.waiting[oid], out[oid]
    target = max(plant.day + 1, o.due - build_days(plant, o) + 1)
    supply, ahead = proj.supply(moved, extra), dict.fromkeys(plant.parts, 0)
    for i in sequence[:sequence.index(oid) + 1]:
        for p, q in proj.needs[i]:
            ahead[p] += q
    options = {}
    for p, when in parts.items():
        if when <= target:
            continue
        choices = []
        for po in plant.pos:
            if po.part == p and po.kind == "normal" and po.id not in moved:
                new = plant.rush_day(po)
                if new < expected_arrival(plant, po):
                    choices.append((plant.rush_cost(po), new, ("rush", po.id)))
        if plant.parts[p].spot:
            day = plant.day + plant.cfg.spot_lead
            short = ahead[p] - max(total for d, total in supply[p] if d <= max(day, target) or d == plant.day)
            if short > 0:
                choices.append((plant.spot_cost(p, short), day, ("spot", p, short)))
        options[p] = choices
    singles = [[c] for cs in options.values() for c in cs]
    together = []
    if len(options) > 1 and all(options.values()):
        together = [[min(cs, key=lambda c: (max(0, c[1] - target), c[0])) for cs in options.values()],
                    [min(cs, key=lambda c: c[0]) for cs in options.values()]]
    return singles + together


def apply_plan(steps, plant, moved, extra):
    moved, extra = dict(moved), list(extra)
    for s in steps:
        if s[0] == "rush":
            moved[s[1]] = plant.rush_day(next(p for p in plant.pos if p.id == s[1]))
        elif s[0] == "spot":
            extra.append((s[1], plant.day + plant.cfg.spot_lead, s[2]))
    return moved, extra


def _helps(proj, before, after):
    rows = []
    for oid, (fin, *_rest) in after.items():
        was, due = before[oid][0], next(o.due for o in proj.plant.orders if o.id == oid)
        if was != fin and (was > due or fin > due):
            rows.append({"order": oid, "before": was, "after": fin, "due": due})
    return sorted(rows, key=lambda r: r["after"] - r["before"])


def plan(plant: Plant, settings: Settings | None = None, blocked=frozenset()):
    """Returns (decisions, projection before, projection after). Changes nothing in the plant.

    `blocked` holds what a person has already turned down today: purchase order ids, part ids, or "sequence".
    """
    s = settings or Settings()
    proj = Projection(plant)
    current = [o.id for o in plant.waiting()]
    base_cost, base = proj.run(current)
    decisions, moved, extra = [], {}, []
    cost, out, sequence = base_cost, base, current
    if not current:
        return decisions, (base_cost, base), (cost, out)

    def resequence():
        nonlocal cost, out, sequence
        if not s.resequence or "sequence" in blocked:
            return
        new, c, o = better_sequence(plant, proj, sequence, proj.supply(moved, extra))
        if cost - c >= s.min_gain:
            decisions.append(Decision("sequence", 0.0, cost - c, [("sequence", new)], _helps(proj, out, o)))
            cost, out, sequence = c, o, new

    resequence()
    for _ in range(s.max_fixes):
        best = None
        late = [i for i in sequence if out[i][0] > proj.waiting[i].due]
        for oid in late:
            for bundle in fixes_for(plant, proj, oid, out, sequence, moved, extra):
                price = sum(b[0] for b in bundle)
                steps = [b[2] for b in bundle]
                if any(x[1] in blocked for x in steps):
                    continue
                m, e = apply_plan(steps, plant, moved, extra)
                c, o = proj.run(sequence, proj.supply(m, e))
                gain = cost - c
                if gain >= s.margin * price and gain - price >= s.min_gain and (best is None or gain - price > best[0]):
                    best = (gain - price, price, gain, steps, m, e, c, o)
        if not best:
            break
        _, price, gain, steps, moved, extra, c, o = best
        decisions.append(Decision(steps[0][0], price, gain, steps, _helps(proj, out, o)))
        cost, out = c, o
        resequence()
    for d in decisions:
        d.reason = explain(plant, d)
    return decisions, (base_cost, base), (cost, out)


def title(plant, d):
    parts = []
    for s in d.steps:
        if s[0] == "rush":
            po = next(p for p in plant.pos if p.id == s[1])
            parts.append(f"Rush {po.id}: {po.qty} x {plant.parts[po.part].name}")
        elif s[0] == "spot":
            parts.append(f"Buy {s[2]} x {plant.parts[s[1]].name} from a distributor")
        else:
            now, new = [o.id for o in plant.waiting()], s[1]
            up = [i for i in new if i in now and new.index(i) < now.index(i)]
            helped = [h["order"] for h in d.helps if h["after"] < h["before"] and h["order"] in up]
            parts.append("Build " + ", ".join((helped or up)[:3]) + " sooner")
    return " and ".join(parts)


def days(n):
    return f"{n} working day" + ("" if n == 1 else "s")


def explain(plant, d):
    """One plain sentence, built only from the figures the decision was made on."""
    better = sorted((h for h in d.helps if h["after"] < h["before"]), key=lambda h: h["after"] - h["before"])
    who = "; ".join(f"{h['order']} finishes {plant.label(h['after'])} instead of {plant.label(h['before'])}, due {plant.label(h['due'])}" for h in better[:2])
    if len(better) > 2:
        who += f". {len(better) - 2} more order{'s' if len(better) > 3 else ''} also finish{'es' if len(better) == 3 else ''} sooner"
    worse = "; ".join(f"{h['order']} moves to {plant.label(h['after'])}, " + (days(h["after"] - h["due"]) + " late" if h["after"] > h["due"] else "still on time") for h in d.helps if h["after"] > h["before"])
    worse = f" To make room, {worse}." if worse else ""
    if d.kind == "sequence":
        return f"A different build order avoids about ${d.avoids:,.0f} of late charges. {who}.{worse}"
    return f"Spending ${d.cost:,.0f} avoids about ${d.avoids:,.0f} of late charges. {who}.{worse}"


def execute(plant: Plant, d: Decision):
    for step in d.steps:
        if step[0] == "rush":
            plant.rush(step[1])
        elif step[0] == "spot":
            plant.spot(step[1], step[2])
        else:
            rest = [i for i in plant.sequence if i not in step[1]]
            plant.sequence = list(step[1]) + rest
            plant.actions += 1


# ---------------------------------------------------------------- policies compared in the benchmark
def agent_policy(settings=None, approval_days=0):
    """Every decision approved, either at once or the next working day."""
    queue = []

    def decide(plant):
        if settings and not settings.resequence:
            plant.sequence.sort(key=lambda o: (plant.order(o).due, o))
        for d in queue:
            try_execute(plant, d)
        queue.clear()
        found = plan(plant, settings)[0]
        if approval_days:
            queue.extend(found)
        else:
            for d in found:
                execute(plant, d)
        return True
    return decide


def try_execute(plant, d):
    """Approve a decision made earlier, skipping steps that no longer apply."""
    for step in d.steps:
        if step[0] == "rush":
            po = next((p for p in plant.pos if p.id == step[1]), None)
            if po is None or po.kind != "normal" or plant.rush_day(po) >= expected_arrival(plant, po):
                continue
        if step[0] == "sequence":
            step = ("sequence", [i for i in step[1] if i in plant.sequence])
        execute(plant, Decision(d.kind, d.cost, d.avoids, [step]))


def wait_policy(reserve=True):
    """Build in due-date order and wait for parts."""
    def decide(plant):
        plant.sequence.sort(key=lambda o: (plant.order(o).due, o))
        return reserve
    return decide


def rush_policy(window, check=None, first="due", trusting=False):
    """Common practice: rush whatever is short for any order due soon, at the cheapest price that arrives in time.

    It expects parts on the same dates the agent does, so both know how late each supplier tends to be.
    With `check`, a careful planner's version: pay only if the fee is below `check` times the late charge it should avoid.
    `first` sets the build order: "due" for the earliest due date, "urgent" for the costliest and closest to due.
    `trusting` takes suppliers at their word until they admit a delay. It is reported only to show what that costs.
    """
    def expect(plant, po):
        return po.promised if trusting and po.known is None else expected_arrival(plant, po)

    def decide(plant):
        rank = (lambda o: o.due) if first == "due" else (lambda o: urgency(plant, o))
        plant.sequence.sort(key=lambda i: (rank(plant.order(i)), i))
        free = dict(plant.stock)
        incoming = {p: sorted(([expect(plant, po), po.qty, po] for po in plant.pos if po.part == p), key=lambda r: r[0]) for p in plant.parts}
        for o in plant.waiting():
            need_by = max(plant.day + 1, o.due - build_days(plant, o) + 1)
            for p, q in o.needs.items():
                short = q - free[p]
                free[p] = max(0, free[p] - q)
                for row in incoming[p]:                     # parts already due in time
                    if short > 0 and row[0] <= need_by:
                        take = min(short, row[1])
                        row[1] -= take
                        short -= take
                if short <= 0 or o.due - plant.day > window:
                    continue
                options = [(plant.rush_cost(r[2]), plant.rush_day(r[2]), r) for r in incoming[p] if r[2].kind == "normal" and r[1] > 0 and plant.rush_day(r[2]) < r[0]]
                if plant.parts[p].spot:
                    options.append((plant.spot_cost(p, short), plant.day + plant.cfg.spot_lead, None))
                if not options:
                    continue
                fee, when, row = min(options, key=lambda c: (max(0, c[1] - need_by), c[0]))
                if check is not None:
                    later = next((r[0] for r in incoming[p] if r[1] > 0), plant.day + plant.parts[p].lead + (0 if trusting else round(expected_slip(plant, plant.parts[p].supplier))))
                    if fee > check * o.late_rate * (max(need_by, later) - max(need_by, when)):
                        continue
                if row is None:
                    plant.spot(p, short)
                else:
                    plant.rush(row[2].id)
                    row[0], row[1] = when, max(0, row[1] - short)
        return True
    return decide


def shortage_lines(plant, window=10):
    """Lines a planner would see on a shortage report: one per part an order due soon cannot get from stock."""
    free, lines = dict(plant.stock), 0
    for o in sorted(plant.waiting(), key=lambda o: (o.due, o.id)):
        for p, q in o.needs.items():
            if free[p] < q and o.due - plant.day <= window:
                lines += 1
            free[p] = max(0, free[p] - q)
    return lines


def product_name(order):
    return PRODUCTS[order.product].name
