"""A made-to-order conveyor plant, simulated one working day at a time.

Every price, lead time and late rate below is an assumption made up for this project, not company data.
The plant never looks at which policy is running it: orders and supplier delays are drawn from the seed,
so two policies given the same seed face the same customers and the same suppliers.
"""
from __future__ import annotations

import copy
import math
import random
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Supplier:
    id: str
    name: str
    p_late: float      # chance that a delivery misses its promised date
    mean_slip: float   # average working days late, when it is late


@dataclass(frozen=True)
class Part:
    id: str
    name: str
    supplier: str
    price: float
    lead: int          # promised lead time, working days
    spot: bool         # can a distributor supply it at short notice?


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    price: float
    hours: float       # assembly hours per unit
    mix: float         # share of customer orders
    bom: dict


SUPPLIERS = {s.id: s for s in (
    Supplier("S1", "Drive components", 0.30, 5.0),
    Supplier("S2", "Rollers and idlers", 0.20, 3.0),
    Supplier("S3", "Belting", 0.15, 3.0),
    Supplier("S4", "Bearings and hardware", 0.12, 2.0),
    Supplier("S5", "Sensors and controls", 0.35, 6.0),
    Supplier("S6", "Sheet metal", 0.25, 4.0),
)}

PARTS = {p.id: p for p in (
    Part("GM-075", "Gearmotor, 0.75 kW", "S1", 310.0, 15, True),
    Part("GM-150", "Gearmotor, 1.5 kW", "S1", 465.0, 18, True),
    Part("RL-050", "Drive roller, 50 mm", "S2", 14.5, 10, False),
    Part("RL-089", "Head pulley, 89 mm", "S2", 96.0, 12, False),
    Part("BT-600", "PVC belt, 600 mm (m)", "S3", 22.0, 9, False),
    Part("BR-205", "Flange bearing, 25 mm", "S4", 9.2, 8, True),
    Part("HW-KIT", "Fastener kit", "S4", 6.0, 5, True),
    Part("PE-018", "Photo-eye sensor", "S5", 41.0, 10, True),
    Part("VF-110", "Speed drive, 1.5 kW", "S5", 285.0, 16, True),
    Part("SF-300", "Side frame, 3 m", "S6", 128.0, 12, False),
    Part("LG-SET", "Leg set", "S6", 64.0, 10, False),
)}

PRODUCTS = {p.id: p for p in (
    Product("BC3", "Belt conveyor, 3 m", 2450.0, 5.0, 0.30,
            {"GM-075": 1, "RL-089": 2, "RL-050": 10, "BT-600": 7, "BR-205": 4, "SF-300": 2, "LG-SET": 2, "HW-KIT": 1}),
    Product("BC6", "Belt conveyor, 6 m", 4300.0, 8.0, 0.20,
            {"GM-150": 1, "RL-089": 2, "RL-050": 20, "BT-600": 13, "BR-205": 4, "SF-300": 4, "LG-SET": 3, "HW-KIT": 2}),
    Product("RC3", "Powered roller conveyor, 3 m", 3150.0, 6.0, 0.25,
            {"GM-075": 1, "RL-050": 40, "BR-205": 4, "PE-018": 1, "SF-300": 2, "LG-SET": 2, "HW-KIT": 2}),
    Product("MG1", "Merge unit", 6800.0, 14.0, 0.12,
            {"GM-075": 2, "VF-110": 1, "RL-050": 24, "PE-018": 4, "BR-205": 8, "SF-300": 3, "LG-SET": 2, "HW-KIT": 2}),
    Product("IN4", "Incline conveyor, 4 m", 5200.0, 10.0, 0.13,
            {"GM-150": 1, "VF-110": 1, "RL-089": 2, "RL-050": 14, "BT-600": 9, "BR-205": 4, "PE-018": 2, "SF-300": 3, "LG-SET": 2, "HW-KIT": 2}),
)}


@dataclass(frozen=True)
class Config:
    """Assumptions that the benchmark varies to see where the result stops holding."""
    orders_per_day: float = 1.15
    hours_per_day: float = 28.0
    crew_hours: float = 16.0          # most hours one order can absorb in a day
    safety_days: float = 7.0          # safety stock, in days of average use
    lot_days: float = 12.0            # purchase lot, in days of average use
    late_rates: tuple = (0.01, 0.02, 0.04)   # cost per working day late, as a share of order value
    late_weights: tuple = (0.5, 0.35, 0.15)
    slip_scale: float = 1.0           # multiplies every supplier's chance of being late
    notice: int = 2                   # days before the promised date that a supplier admits a delay
    rush_fixed: float = 150.0         # rushing a purchase order already placed
    rush_share: float = 0.08
    spot_fixed: float = 75.0          # buying from a distributor instead
    spot_premium: float = 0.40
    spot_lead: int = 3


@dataclass
class PO:
    id: str
    part: str
    qty: int
    placed: int
    promised: int
    arrives: int                      # hidden from every policy until `known`
    known: int | None = None          # arrival date the supplier has confirmed
    kind: str = "normal"              # normal | rushed | spot


@dataclass
class Order:
    id: str
    product: str
    qty: int
    placed: int
    due: int
    value: float
    late_rate: float                  # dollars per working day late
    started: int | None = None
    finished: int | None = None
    hours_left: float = 0.0

    @property
    def needs(self):
        return {p: q * self.qty for p, q in PRODUCTS[self.product].bom.items()}


def unit_demand():
    """Average units of each part used per product unit ordered, across the mix."""
    return {p: sum(x.mix * x.bom.get(p, 0) for x in PRODUCTS.values()) for p in PARTS}


def label(day):
    """Working day 62 is Wednesday of week 13."""
    return f"{('Mon', 'Tue', 'Wed', 'Thu', 'Fri')[day % 5]} wk {day // 5 + 1}"


AVG_QTY = 2.5                         # order sizes are 1 to 4
CUSTOMERS = 24


@dataclass
class Plant:
    seed: int
    cfg: Config = field(default_factory=Config)
    day: int = 0
    stock: dict = field(default_factory=dict)
    pos: list = field(default_factory=list)
    orders: list = field(default_factory=list)      # open orders
    shipped: list = field(default_factory=list)
    sequence: list = field(default_factory=list)    # build priority, order ids
    slips: dict = field(default_factory=dict)       # supplier -> observed days late, oldest first
    cost: dict = field(default_factory=lambda: {"late": 0.0, "rush": 0.0, "spot": 0.0})
    actions: int = 0
    counter: int = 1000
    parts = PARTS                     # a planner's own data replaces these three (see yourdata.py)
    horizon = 90                      # working days the planning code looks ahead
    label = staticmethod(label)

    def __post_init__(self):
        if not self.stock:
            use = unit_demand()
            for p in PARTS:
                per_day = use[p] * AVG_QTY * self.cfg.orders_per_day
                self.stock[p] = math.ceil(per_day * (self.cfg.safety_days + self.cfg.lot_days + PARTS[p].lead / 2))
            self.slips = {s: [] for s in SUPPLIERS}

    # -- fixed planning parameters
    def per_day(self, part):
        return unit_demand()[part] * AVG_QTY * self.cfg.orders_per_day

    def _rng(self, *key):
        return random.Random("|".join(map(str, (self.seed, *key))))

    def _slip(self, part, day, scale=1.0):
        s, r = SUPPLIERS[PARTS[part].supplier], self._rng("po", part, day)
        if r.random() >= min(0.95, s.p_late * self.cfg.slip_scale * scale):
            return 0
        return 1 + min(20, int(r.expovariate(1 / s.mean_slip)))

    def order(self, oid):
        return next((o for o in self.orders if o.id == oid), None)

    def waiting(self):
        """Open orders that have not been issued their parts yet, in build sequence."""
        rank = {o: i for i, o in enumerate(self.sequence)}
        return sorted((o for o in self.orders if o.started is None), key=lambda o: (rank.get(o.id, 10**6), o.due, o.id))

    # -- one working day
    def morning(self):
        """Receive parts, hear from suppliers, take new orders, run the ordinary replenishment."""
        for po in [p for p in self.pos if p.arrives <= self.day]:
            self.stock[po.part] += po.qty
            if po.kind == "normal":
                self.slips[PARTS[po.part].supplier].append(po.arrives - po.promised)
            self.pos.remove(po)
        for po in self.pos:
            if po.known is None and po.promised - self.day <= self.cfg.notice:
                po.known = po.arrives
        self._new_orders()
        self._replenish()

    def _new_orders(self):
        r = self._rng("orders", self.day)
        n, p, limit = 0, 1.0, math.exp(-self.cfg.orders_per_day)
        while (p := p * r.random()) > limit:
            n += 1
        for i in range(n):
            prod = r.choices(list(PRODUCTS.values()), [x.mix for x in PRODUCTS.values()])[0]
            qty, rate = r.randint(1, 4), r.choices(self.cfg.late_rates, self.cfg.late_weights)[0]
            value = prod.price * qty
            oid = f"WO-{self.day:03d}{'ABCDEFGHIJKLMNOP'[i]}"
            self.orders.append(Order(oid, prod.id, qty, self.day, self.day + r.randint(10, 20), value, round(value * rate, 2), hours_left=prod.hours * qty))
            self.sequence.append(oid)

    def _replenish(self):
        """What an ERP's material planning run does: cover open orders plus safety stock, in fixed lots."""
        need = dict.fromkeys(PARTS, 0)
        for o in self.orders:
            if o.started is None:
                for p, q in o.needs.items():
                    need[p] += q
        for p, part in PARTS.items():
            position = self.stock[p] + sum(x.qty for x in self.pos if x.part == p) - need[p]
            safety = self.per_day(p) * self.cfg.safety_days
            if position < safety:
                lot = max(1, math.ceil(self.per_day(p) * self.cfg.lot_days))
                self._place(p, lot * math.ceil((safety - position) / lot), part.lead, self._slip(p, self.day), "normal")

    def _place(self, part, qty, lead, slip, kind):
        self.counter += 1
        po = PO(f"PO-{self.counter}", part, qty, self.day, self.day + lead, self.day + lead + slip, kind=kind)
        if po.promised - self.day <= self.cfg.notice or kind == "spot":
            po.known = po.arrives
        self.pos.append(po)
        return po

    # -- what a planner can do about a shortage
    def rush_cost(self, po):
        return round(self.cfg.rush_fixed + self.cfg.rush_share * po.qty * self.parts[po.part].price, 2)

    def rush_day(self, po):
        left = (po.known if po.known is not None else po.promised) - self.day
        return self.day + max(2, math.ceil(left * 0.4))

    def spot_cost(self, part, qty):
        """Only the extra paid over the normal price: the parts themselves get used either way."""
        return round(self.cfg.spot_fixed + self.cfg.spot_premium * qty * self.parts[part].price, 2)

    def rush(self, po_id):
        po = next(p for p in self.pos if p.id == po_id)
        if po.kind != "normal":
            raise ValueError(f"{po_id} has already been rushed or bought at short notice")
        self.cost["rush"] += self.rush_cost(po)
        late = 2 if self._rng("rush", po.part, po.placed).random() < 0.15 else 0   # rushing can slip too
        po.arrives = po.known = min(po.arrives, self.rush_day(po) + late)
        po.kind = "rushed"
        self.actions += 1
        return po

    def spot(self, part, qty):
        if not PARTS[part].spot:
            raise ValueError(f"No distributor stocks {part}")
        if qty < 1:
            raise ValueError("Quantity must be at least 1")
        self.cost["spot"] += self.spot_cost(part, qty)
        self.actions += 1
        return self._place(part, qty, self.cfg.spot_lead, 0, "spot")

    def afternoon(self, reserve=True):
        """Issue parts in build sequence, assemble, ship, and charge for anything late."""
        free = dict(self.stock)
        for o in self.waiting():
            needs = o.needs
            if all(free[p] >= q for p, q in needs.items()):
                for p, q in needs.items():
                    self.stock[p] -= q
                    free[p] -= q
                o.started = self.day
            elif reserve:
                for p, q in needs.items():
                    free[p] = max(0, free[p] - q)
        hours = self.cfg.hours_per_day
        for o in sorted((o for o in self.orders if o.started is not None), key=lambda o: (o.started, o.due, o.id)):
            work = min(hours, self.cfg.crew_hours, o.hours_left)
            o.hours_left -= work
            hours -= work
            if o.hours_left <= 1e-9:
                o.finished = self.day
        for o in self.orders:
            if o.finished is None and self.day >= o.due:
                self.cost["late"] += o.late_rate
        done = [o for o in self.orders if o.finished is not None]
        self.shipped += done
        self.orders = [o for o in self.orders if o.finished is None]
        gone = {o.id for o in done}
        self.sequence = [s for s in self.sequence if s not in gone]
        self.day += 1

    def total(self):
        return sum(self.cost.values())

    def clone(self):
        return copy.deepcopy(self)
