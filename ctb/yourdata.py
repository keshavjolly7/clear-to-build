"""Plans a real shortage list from an Excel workbook.

The planning itself is `agent.plan`, unchanged: the same deterministic search the benchmark tested. This file only turns the
workbook into what that code expects, says what looks wrong in plain words, and writes the answer back to Excel.
It runs on this computer, or inside the web page through Pyodide. It never sends the workbook anywhere.
"""
from __future__ import annotations

import base64
import datetime as dt
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal

from . import excel
from .agent import Projection, Settings, build_days, expected_arrival, plan, title
from .plant import PO, Config, Order, Part, Plant

MAX_ORDERS = 300                 # about ten seconds in a browser, and it climbs quickly after that
MAX_DAYS = 1300                  # five years of work
BIGGEST = 1e9                    # in any cell
MAX_FIXES = 60                   # the simulated plant is small and never needs more than six a day. A bigger one can

# field: (heading in the sample file, other headings accepted, kind of value). SAP's own column names are included.
SHEETS = {
    "orders": ("Orders", ("production orders", "work orders", "open orders", "sales orders", "jobs"), {
        "id": ("Order", ("order number", "order no", "production order", "work order", "sales order", "sales document", "job", "job number"), "id"),
        "product": ("Product", ("material", "material number", "item", "item number", "product number", "finished good"), "id"),
        "name": ("Product description", ("description", "material description", "product name", "item description"), "text"),
        "qty": ("Quantity", ("qty", "order quantity", "open quantity", "open qty", "order quantity gmein", "target quantity"), "number"),
        "due": ("Due date", ("due", "ship date", "required date", "requested delivery date", "basic finish date", "basic fin date", "delivery date"), "date"),
        "hours": ("Assembly hours left", ("hours left", "remaining hours", "hours", "assembly hours", "labor hours"), "number"),
        "value": ("Order value", ("value", "net value", "amount", "sales value"), "number"),
        "late": ("Late charge per day", ("late charge", "penalty per day", "late penalty per day", "cost per day late"), "number"),
        "started": ("Started", ("start date", "actual start date", "actual start", "in progress"), "started"),
        "rank": ("Build priority", ("priority", "sequence", "build sequence", "build order"), "number")}),
    "parts": ("Parts", ("stock", "inventory", "materials", "items", "part master"), {
        "id": ("Part", ("part number", "part no", "material", "material number", "item", "item number", "component", "sku"), "id"),
        "name": ("Description", ("material description", "part description", "item description", "name"), "text"),
        "supplier": ("Supplier", ("vendor", "supplier name", "vendor name", "name of vendor"), "text"),
        "stock": ("On hand", ("qty on hand", "quantity on hand", "on hand quantity", "unrestricted", "unrestricted stock", "unrestricted use stock", "stock", "available"), "number"),
        "price": ("Unit price", ("price", "unit cost", "cost", "standard price", "moving price", "net price"), "number"),
        "lead": ("Lead time (working days)", ("lead time", "lead time days", "lead time working days"), "number"),
        "lead_calendar": ("Lead time (calendar days)", ("planned delivery time", "planned deliv time", "lead time in calendar days"), "number"),
        "spot": ("Distributor stocks it", ("distributor", "distributor available", "available from distributor"), "yesno")}),
    "pos": ("Purchase orders", ("pos", "open pos", "open purchase orders", "purchasing documents"), {
        "id": ("Purchase order", ("po", "po number", "po no", "purchase order number", "purchasing document"), "id"),
        "part": ("Part", ("part number", "part no", "material", "material number", "item", "item number", "component", "sku"), "id"),
        "qty": ("Open quantity", ("open qty", "still to be delivered qty", "still to be delivered", "quantity open", "remaining quantity", "quantity", "qty", "order quantity"), "number"),
        "promised": ("Promised date", ("promise date", "delivery date", "due date", "due", "expected date", "statistical delivery date"), "date"),
        "known": ("Supplier confirmed date", ("confirmed date", "supplier confirmed", "acknowledged date", "confirmation date", "confirmed delivery date"), "date"),
        "can_rush": ("Can be rushed", ("rushable", "can rush", "can expedite"), "yesno"),
        "fee": ("Rush fee quoted", ("rush fee", "expedite fee", "expedite cost"), "number"),
        "fast": ("Rush date quoted", ("rush date", "expedited date", "expedite date"), "date")}),
    "bom": ("BOM", ("bill of materials", "bills of material", "bill of material", "boms"), {
        "product": ("Product", ("parent", "parent item", "parent part", "assembly", "finished good", "material", "material number"), "id"),
        "part": ("Part", ("component", "component number", "child", "child item", "component part", "part number"), "id"),
        "per": ("Quantity per unit", ("quantity per", "qty per", "qty per unit", "component quantity", "comp qty cun", "usage", "quantity", "qty"), "number")}),
    "suppliers": ("Suppliers", ("vendors", "supplier history", "supplier performance"), {
        "supplier": ("Supplier", ("vendor", "supplier name", "vendor name", "name of vendor"), "text"),
        "slip": ("Average days late", ("avg days late", "average working days late", "mean days late"), "number"),
        "seen": ("Deliveries counted", ("deliveries", "number of deliveries", "receipts"), "number")}),
}
REQUIRED = {"orders": ("id", "product", "qty", "due", "hours"), "parts": ("id", "stock"), "pos": ("id", "part", "qty", "promised"), "bom": ("product", "part", "per"), "suppliers": ("supplier", "slip")}

# setting: (label in the sample file, kind, default, lowest, highest)
SETTINGS = {
    "date": ("Plan date", "date", None, None, None),
    "hours": ("Assembly hours per working day", "number", None, 0.1, 100_000),
    "crew": ("Most hours one order can use in a day", "number", None, 0.1, 100_000),
    "window": ("Plan orders due within (working days)", "number", 30, 1, 250),
    "rush_fixed": ("Rush fee, fixed ($)", "number", 150, 0, 1e9),
    "rush_share": ("Rush fee, % of the purchase value", "number", 0.08, 0, 1),
    "rush_cut": ("Rushing cuts the remaining wait to (%)", "number", 0.40, 0, 1),
    "spot_fixed": ("Distributor fee, fixed ($)", "number", 75, 0, 1e9),
    "spot_premium": ("Distributor price above normal (%)", "number", 0.40, 0, 5),
    "spot_lead": ("Distributor delivery (working days)", "number", 3, 1, 250),
    "late_share": ("Late charge per day, % of order value", "number", 0.02, 0, 1),
    "min_gain": ("Ignore changes that save less than ($)", "number", 100, 0, 1e9),
}
SHARES = {"rush_share": 1, "rush_cut": 1.0001, "spot_premium": 5.0001, "late_share": 1}       # from here up, 8 was typed where 8% was meant


def norm(t):
    return re.sub(r"[^a-z0-9]+", " ", str(t).lower()).strip()


def key(v):
    """Part 0001234 typed as text matches 1234 typed as a number."""
    t = str(v).strip().upper()
    return t.lstrip("0") or "0" if t.isdigit() else t


def number(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v if math.isfinite(v) else None
    t = str(v).strip().replace(" ", "").replace("$", "").replace("−", "-")
    t = "-" + t[:-1] if t.endswith("-") else "-" + t[1:-1] if t.startswith("(") and t.endswith(")") else t       # SAP and accounting minus signs
    share, t = t.endswith("%"), t.rstrip("%").strip()
    if not re.fullmatch(r"-?(\d+|\d{1,3}(,\d{3})+)?(\.\d+)?", t) or not re.search(r"\d", t):
        return None
    n = float(t.replace(",", "")) / (100 if share else 1)
    return int(n) if n.is_integer() else n


def date(v, old_dates=False):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        days = int(v) + (1462 if old_dates else 0)
        return dt.date(1899, 12, 30) + dt.timedelta(days) if 36526 <= days < 73051 else None        # 2000 to 2099
    t = re.split(r"[ T]\d{1,2}:\d{2}", str(v).strip())[0]
    t = re.sub(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+", "", t, flags=re.I)
    for f in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d.%m.%Y", "%Y%m%d", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%Y/%m/%d"):
        try:
            d = dt.datetime.strptime(t, f).date()
            return d if 2000 <= d.year < 2100 else None
        except ValueError:
            pass
    return None


def yesno(v):
    t = str(v).strip().lower()
    return True if t in ("yes", "y", "true", "1", "x") else False if t in ("no", "n", "false", "0", "") else None


def exact(n):
    """Whole numbers stay whole. Anything else becomes a Decimal, so 3 x 0.1 m is exactly 0.3 m."""
    n = round(n, 6) if isinstance(n, float) else n
    return int(n) if n == int(n) else n if isinstance(n, Decimal) else Decimal(repr(n))


def clean(q):
    q = exact(q)
    return q if isinstance(q, int) else float(q)


def workday(d, late=False):
    """Number of a working day. A weekend counts as the Friday before, or with `late` as the Monday after."""
    n = d.toordinal() - 1
    return n // 7 * 5 + min(n % 7, 5 if late else 4)


class Problems(Exception):
    pass


class Checks:
    """Collects what is wrong, grouped so that 40 bad rows make one line."""

    def __init__(self):
        self.found = {True: {}, False: {}}

    def _add(self, fatal, sheet, row, what):
        self.found[fatal].setdefault((sheet, what), []).append(row)

    def stop(self, sheet, row, what):
        self._add(True, sheet, row, what)

    def note(self, sheet, row, what):
        self._add(False, sheet, row, what)

    def lines(self, fatal):
        out = []
        for (sheet, what), rows in self.found[fatal].items():
            rows = sorted({r for r in rows if r})
            where = f"{sheet}, row{'s' if len(rows) > 1 else ''} {', '.join(map(str, rows[:8]))}{f' and {len(rows) - 8} more' if len(rows) > 8 else ''}" if rows else sheet
            out.append({"where": where, "what": what})
        return out


@dataclass
class OwnOrder(Order):
    parts_needed: dict = field(default_factory=dict)
    product_name: str = ""
    row: int = 0                      # in the workbook

    @property
    def needs(self):
        return self.parts_needed


class OwnPlant(Plant):
    """The planner's own orders, stock and purchase orders. Day 0 is the plan date, and days are working days."""

    def __init__(self, base, cfg, parts, names, rush_cut, quotes):
        super().__init__(0, cfg, stock={"": 0})
        self.base, self.parts, self.names, self.rush_cut, self.quotes = base, parts, names, rush_cut, quotes
        self.stock = dict.fromkeys(parts, 0)
        self.label = lambda day: show(self.date(day), base)

    def date(self, day):
        n = workday(self.base) + day
        return dt.date.fromordinal(n // 5 * 7 + n % 5 + 1)

    def rush_cost(self, po):
        fee = self.quotes.get(po.id, (None, None))[0]
        return round(fee, 2) if fee is not None else round(self.cfg.rush_fixed + self.cfg.rush_share * float(po.qty) * self.parts[po.part].price, 2)

    def rush_day(self, po):
        fast = self.quotes.get(po.id, (None, None))[1]
        if fast is not None:
            return fast
        left = (po.known if po.known is not None else po.promised) - self.day
        return self.day + max(2, math.ceil(round(left * self.rush_cut, 9)))

    def spot_cost(self, part, qty):
        return round(self.cfg.spot_fixed + self.cfg.spot_premium * float(qty) * self.parts[part].price, 2)


def show(d, base):
    return f"{d:%a}, {d:%b} {d.day}" + (f", {d.year}" if abs((d - base).days) > 180 else "")


# ---------------------------------------------------------------- reading the workbook
def find_sheet(book, name, others):
    names = {norm(n): n for n in book}
    return next((names[w] for w in (norm(name), *others) if w in names), None)


def table(book, which, checks):
    """Rows of one sheet as [{field: raw value, "row": number}], with headings matched by name in any order."""
    name, others, fields = SHEETS[which]
    found = find_sheet(book, name, others)
    if found is None:
        if which != "suppliers":
            checks.stop(name, None, "This sheet is missing. Sheets found: " + (", ".join(list(book)[:8]) or "none") + ".")
        return []
    rows = book[found]
    wanted = {f: [norm(h), *[norm(o) for o in o_]] for f, (h, o_, _) in fields.items()}
    best, at = {}, 0
    for i, (_, cells) in enumerate(rows[:15]):                                # the headings may sit under a title
        heads, cols, taken = [norm(c) if isinstance(c, str) else "" for c in cells], {}, set()
        for place in range(max(map(len, wanted.values()))):                  # best-matching names are placed first
            for f, names in wanted.items():
                if f not in cols and place < len(names) and names[place] in heads:
                    col = heads.index(names[place])
                    if col not in taken:
                        cols[f] = col
                        taken.add(col)
        if len(cols) > len(best):
            best, at = cols, i + 1
    for f in REQUIRED[which]:
        if f not in best:
            checks.stop(found, None, f"The column “{fields[f][0]}” is missing.")
    if any(f not in best for f in REQUIRED[which]):
        return []
    return [{"row": n, "sheet": found, **{f: cells[c] if c < len(cells) else None for f, c in best.items()}} for n, cells in rows[at:]]


def value(row, f, kind, checks, heading, old_dates):
    """One cell, or None if it is blank. Something unreadable stops the plan rather than being guessed."""
    v = row.get(f)
    if blank(v):
        return None
    if kind in ("id", "text"):
        return re.sub(r"\s+", " ", str(v)).strip()
    got = number(v) if kind == "number" else date(v, old_dates) if kind == "date" else yesno(v)
    if kind == "number" and got is not None and abs(got) > BIGGEST:
        checks.stop(row["sheet"], row["row"], f"“{heading}” is too large to be right.")
        return None
    if got is None:
        checks.stop(row["sheet"], row["row"], f"“{heading}” should be a {'number' if kind == 'number' else 'date' if kind == 'date' else 'yes or no'}. It says “{str(v)[:30]}”.")
    if kind == "date" and isinstance(v, str) and (m := re.match(r"(\d{1,2})/(\d{1,2})/", v.strip())) and int(m[1]) <= 12 and int(m[2]) <= 12:
        checks.note(row["sheet"], row["row"], f"“{heading}” is typed as text. It was read as month/day/year.")
    return got


def settings(book, checks, old_dates, today):
    found = find_sheet(book, "Settings", ("setup", "assumptions"))
    rows = {norm(c[0]): (n, c[1] if len(c) > 1 else None) for n, c in book.get(found, []) if c and c[0] is not None}
    out, used = {}, []
    for k, (label, kind, default, low, high) in SETTINGS.items():
        n, raw = rows.get(norm(label), (None, None))
        v = value({"v": raw, "row": n, "sheet": found}, "v", kind, checks, label, old_dates)
        if kind == "number" and v is not None and v >= SHARES.get(k, math.inf) and isinstance(raw, (int, float)):
            v = v / 100
        if v is None and not blank(raw):
            v = default                                                       # already reported as unreadable
        elif v is None and default is not None:
            v = default
            used.append(label)
        elif v is not None and low is not None and not low <= v <= high:
            checks.stop(found, n, f"“{label}” is {v:g}, which is outside {low:g} to {high:,.0f}.")
        out[k] = v
    if out["hours"] is None:
        checks.stop(found or "Settings", None, "“Assembly hours per working day” is needed.")
    if used and out["hours"]:
        checks.note(found or "Settings", None, "Blank, so the sample’s figures were used: " + "; ".join(used) + ".")
    out["crew"] = min(out["crew"] or out["hours"] or 1, out["hours"] or 1)
    out["date"] = out["date"] or today
    return out


def blank(v):
    return v is None or not str(v).strip()


def unique(name, taken):
    n, out = 2, name
    while out in taken:
        out, n = f"{name} (line {n})", n + 1
    taken.add(out)
    return out


def load(data: bytes, today: dt.date):
    """The workbook as an OwnPlant ready to plan. Raises Problems or ExcelError if it isn't safe to."""
    checks = Checks()
    book, old = excel.read(data)
    s = settings(book, checks, old, today)
    raw = {w: table(book, w, checks) for w in SHEETS}

    def get(which, row, f):
        head, _, kind = SHEETS[which][2][f]
        return value(row, f, kind, checks, head, old)

    def need(which, row, f, low=None):
        v = get(which, row, f)
        head = SHEETS[which][2][f][0]
        if blank(row.get(f)):
            checks.stop(row["sheet"], row["row"], f"“{head}” is blank.")
        elif v is not None and low is not None and v <= low:
            checks.stop(row["sheet"], row["row"], f"“{head}” must be more than {low}.")
            return None
        return v

    base = s["date"] + dt.timedelta((7 - s["date"].weekday()) % 7 if s["date"].weekday() > 4 else 0)
    zero = workday(base)

    # orders
    orders, taken, later, sequence = [], set(), 0, []
    for r in raw["orders"]:
        oid, product, qty, due = need("orders", r, "id"), need("orders", r, "product"), need("orders", r, "qty", 0), need("orders", r, "due")
        v = r.get("started")
        started = None
        if not blank(v):
            flag = yesno(v)
            began = date(v, old) if flag is None else None
            if flag is None and began is None:
                checks.stop(r["sheet"], r["row"], f"“Started” should be yes, no or a date. It says “{str(v)[:30]}”.")
            started = -1 if flag else min(-1, workday(began) - zero) if began and began <= base else None
        if due and started is None and workday(due) - zero > s["window"]:
            later += 1
            continue
        hours, late, worth, rank = need("orders", r, "hours", 0), get("orders", r, "late"), get("orders", r, "value"), get("orders", r, "rank")
        if late is None and worth is None:
            checks.stop(r["sheet"], r["row"], "Fill in “Order value” or “Late charge per day”, so the plan knows what being late costs.")
        elif late is None:
            late = round(worth * s["late_share"], 2)
            checks.note(r["sheet"], r["row"], f"No late charge given, so {s['late_share'] * 100:g}% of the order’s value per day was used.")
        if late is not None and late < 0:
            checks.stop(r["sheet"], r["row"], "The late charge can’t be below zero.")
        if None in (oid, product, qty, due, hours, late):
            continue
        name = unique(oid, taken)
        if name != oid:
            checks.note(r["sheet"], r["row"], "This order number is on more than one row. Each row was planned as its own order.")
        orders.append(OwnOrder(name, key(product), exact(qty), 0, workday(due) - zero, worth or 0, late, started=started, hours_left=hours, product_name=get("orders", r, "name") or product, row=r["row"]))
        if rank is not None:
            sequence.append((rank, workday(due), name))
    if later:
        checks.note("Orders", None, f"{later} order{'s' if later > 1 else ''} due more than {s['window']:g} working days ahead {'were' if later > 1 else 'was'} left out. Change this under Settings.")
    if not orders and not checks.found[True]:
        checks.stop("Orders", None, "There are no orders to plan.")
    if len(orders) > MAX_ORDERS:
        checks.stop("Orders", None, f"There are {len(orders)} orders to plan and the limit is {MAX_ORDERS}. Lower “{SETTINGS['window'][0]}” under Settings.")

    work = sum(o.hours_left for o in orders)
    if s["hours"] and work / s["crew"] > MAX_DAYS:
        checks.stop("Orders", None, f"The orders need {work:,.0f} assembly hours, and Settings has {s['hours']:g} a day. Check both.")

    # bills of material, only for what is on order
    wanted, bom = {o.product for o in orders if o.started is None}, {}
    for r in raw["bom"]:
        product = need("bom", r, "product")
        if product is None or key(product) not in wanted:
            continue
        part, per = need("bom", r, "part"), need("bom", r, "per", 0)
        if None not in (part, per):
            lines = bom.setdefault(key(product), {})
            lines[key(part)] = exact(lines.get(key(part), 0) + exact(per))
    if raw["bom"]:
        for o in orders:
            if o.started is None and o.product not in bom:
                checks.stop("Orders", o.row, f"Product “{o.product}” isn’t in the BOM sheet, so its parts are unknown.")
    for o in orders:
        o.parts_needed = {} if o.started is not None else {p: exact(q * o.qty) for p, q in bom.get(o.product, {}).items()}
    used = {p for o in orders for p in o.parts_needed}

    # parts, only those an order needs
    parts, stock, rows, names = {}, {}, {}, {}      # names: each supplier as written
    for r in raw["parts"]:
        pid = need("parts", r, "id")
        if pid is None or key(pid) not in used:
            continue
        k, have = key(pid), get("parts", r, "stock")
        if blank(r.get("stock")):
            checks.note(r["sheet"], r["row"], "“On hand” is blank, so it was counted as 0.")
        elif have is not None and have < 0:
            checks.note(r["sheet"], r["row"], "“On hand” is below zero, so it was counted as 0.")
        have = exact(max(0, have or 0))
        if k in parts:
            stock[k] = exact(stock[k] + have)
            checks.note(r["sheet"], r["row"], "This part is on more than one row. The stock was added together and the rest came from the first row.")
            continue
        lead, calendar, price = get("parts", r, "lead"), get("parts", r, "lead_calendar"), get("parts", r, "price")
        if lead is None and calendar is not None:
            lead = math.ceil(calendar * 5 / 7)
        for v, label in ((lead, "Lead time (working days)"), (price, "Unit price")):
            if v is not None and v < 0:
                checks.stop(r["sheet"], r["row"], f"“{label}” can’t be below zero.")
        who = get("parts", r, "supplier") or ""
        names.setdefault(key(who), who)
        parts[k] = Part(pid, get("parts", r, "name") or pid, key(who), price, lead, bool(get("parts", r, "spot")))
        stock[k], rows[k] = have, r["row"]
    if raw["parts"] and raw["bom"]:
        made = {key(r["product"]) for r in raw["bom"] if r.get("product") is not None}
        for p in sorted(used - set(parts)):
            checks.stop("BOM", None, f"Part “{p}” is needed but isn’t in the Parts sheet." + (" It has a BOM of its own. List the parts it is made from directly under the finished product." if p in made else ""))

    # purchase orders
    pos, quotes, taken, listed = [], {}, set(), {key(r["id"]) for r in raw["parts"] if r.get("id") is not None}
    for r in raw["pos"]:
        pid, part = need("pos", r, "id"), need("pos", r, "part")
        if part is not None and key(part) not in listed:
            checks.note(r["sheet"], r["row"], "This part isn’t in the Parts sheet, so the purchase order was ignored.")
        if part is None or key(part) not in parts:
            continue
        qty = need("pos", r, "qty")
        if qty is not None and qty <= 0:
            checks.note(r["sheet"], r["row"], "Nothing is left to arrive, so the purchase order was ignored.")
            continue
        promised, known, fee, fast = need("pos", r, "promised"), get("pos", r, "known"), get("pos", r, "fee"), get("pos", r, "fast")
        rush = True if blank(r.get("can_rush")) else get("pos", r, "can_rush")
        if None in (pid, qty, promised):
            continue
        name = unique(pid, taken)
        if known is not None and workday(known, True) <= zero:
            checks.note(r["sheet"], r["row"], "The confirmed date has come but the parts aren’t booked in. The plan expects them the next working day.")
        elif known is None and workday(promised, True) <= zero:
            checks.note(r["sheet"], r["row"], "The promised date has come and there is no new one. The plan guesses the next working day or later. Ask the supplier for a date.")
        pos.append(PO(name, key(part), exact(qty), 0, workday(promised, True) - zero, 0, None if known is None else max(1, workday(known, True) - zero), "normal" if rush else "fixed"))
        if fee is not None and fee < 0:
            checks.stop(r["sheet"], r["row"], "The rush fee can’t be below zero.")
        quotes[name] = (fee, None if fast is None else max(1, workday(fast, True) - zero))

    # figures a plan can't do without, asked for only where they matter
    total = {p: stock[p] + sum(x.qty for x in pos if x.part == p) for p in parts}
    asked = dict.fromkeys(parts, 0)
    for o in orders:
        for p, q in o.parts_needed.items():
            asked[p] = asked.get(p, 0) + q
    for k, p in list(parts.items()):
        short = asked[k] > stock[k]
        if p.lead is None and asked[k] > total[k]:
            checks.stop("Parts", rows[k], "A lead time is needed. Open orders need more of this part than there is in stock and on order.")
        if p.price is None and short and (p.spot or any(x.part == k and x.kind == "normal" and quotes[x.id][0] is None for x in pos)):
            checks.stop("Parts", rows[k], "A unit price is needed to work out the rush or distributor fee.")
        parts[k] = Part(p.id, p.name, p.supplier, float(p.price or 0), math.ceil(p.lead or 0), p.spot)

    slips = {p.supplier: [] for p in parts.values()}
    for r in raw["suppliers"]:
        who, slip, seen = need("suppliers", r, "supplier"), get("suppliers", r, "slip"), get("suppliers", r, "seen")
        if who is None or slip is None or key(who) not in slips:
            continue
        n = min(30, int(seen if seen is not None else 10))
        if n > 0:
            slips[key(who)] = [round(slip * n, 6)] + [0] * (n - 1)            # the planner only uses the total and the count
    if not any(slips.values()) and parts:
        checks.note("Suppliers", None, "There is no delivery history, so every supplier is expected to be one working day late unless it has confirmed a date.")
    if checks.found[True]:
        raise Problems(checks)

    cfg = Config(hours_per_day=float(s["hours"]), crew_hours=float(s["crew"]), rush_fixed=s["rush_fixed"], rush_share=s["rush_share"], spot_fixed=s["spot_fixed"], spot_premium=s["spot_premium"], spot_lead=math.ceil(s["spot_lead"]))
    plant = OwnPlant(base, cfg, parts, names, s["rush_cut"], quotes)
    plant.stock, plant.pos, plant.orders, plant.slips = stock, pos, orders, slips
    plant.sequence = [x[-1] for x in sorted(sequence)]
    proj = Projection(plant)
    last = max([0, *proj.fresh.values(), *(d for a in proj.arrivals.values() for d, *_ in a)])
    plant.horizon = last + math.ceil(work / cfg.crew_hours) + 10
    return plant, checks, Settings(min_gain=float(s["min_gain"]), max_fixes=MAX_FIXES)


# ---------------------------------------------------------------- the answer
def analyse(data: bytes, today: dt.date | None = None):
    """Everything the page and the downloaded workbook show, with dates as dates."""
    try:
        plant, checks, how = load(data, today or dt.date.today())
    except excel.ExcelError as e:
        return {"ok": False, "problems": [{"where": "The file", "what": str(e)}], "notes": []}
    except Problems as e:
        return {"ok": False, "problems": e.args[0].lines(True), "notes": e.args[0].lines(False)}
    found, (cost0, before), (cost1, after) = plan(plant, how)
    proj, when = Projection(plant), plant.date
    buys, decisions, sequence = {}, [], [o.id for o in plant.waiting()]
    supplier = {k: plant.names[p.supplier] for k, p in plant.parts.items()}
    for d in found:
        steps = []
        for i, x in enumerate(d.steps):
            if x[0] == "rush":
                po = next(p for p in plant.pos if p.id == x[1])
                steps.append({"do": "Rush a purchase order", "ref": po.id, "part": plant.parts[po.part].id, "name": plant.parts[po.part].name, "supplier": supplier[po.part], "qty": clean(po.qty), "cost": plant.rush_cost(po), "by": when(plant.rush_day(po)), "was": when(expected_arrival(plant, po))})
            elif x[0] == "spot":
                d.steps[i] = (x[0], x[1], exact(x[2]))
                buys[x[1]] = buys.get(x[1], 0) + x[2]
                steps.append({"do": "Buy from a distributor", "ref": None, "part": plant.parts[x[1]].id, "name": plant.parts[x[1]].name, "supplier": "Distributor", "qty": clean(x[2]), "cost": plant.spot_cost(x[1], x[2]), "by": when(plant.day + plant.cfg.spot_lead), "was": None})
            else:
                sequence = list(x[1])
                steps.append({"do": "Change the build order", "ref": None, "part": None, "name": None, "supplier": None, "qty": None, "cost": 0, "by": None, "was": None})
        decisions.append({"title": title(plant, d), "kind": d.kind, "cost": d.cost, "avoids": round(d.avoids, 2), "reason": d.reason, "steps": steps})

    def cause(o):
        """What holds an order up: the part that comes last, or assembly time if every part is there in time."""
        parts = before[o.id][2]
        block = max(parts, key=parts.get) if parts else None
        if block is None or parts[block] <= max(0, o.due - build_days(plant, o) + 1):
            return {"waiting_for": None, "part": None, "expected": None, "from": None}
        po = next((i for d, _, i in proj.arrivals[block] if d == parts[block]), None)
        return {"waiting_for": plant.parts[block].name, "part": plant.parts[block].id, "expected": when(parts[block]), "from": po or "Nothing on order"}

    orders = []
    for o in plant.orders:
        fin0, fin1 = before[o.id][0], after[o.id][0]
        orders.append({"id": o.id, "product": o.product_name, "qty": clean(o.qty), "due": when(o.due), "late_rate": o.late_rate, "before": when(fin0), "late_before": max(0, fin0 - o.due), "after": when(fin1), "late_after": max(0, fin1 - o.due),
                       "building": o.started is not None, "ready": None if o.started is not None else when(after[o.id][1]), **(cause(o) if fin0 > o.due else {"waiting_for": None, "part": None, "expected": None, "from": None})})
    orders.sort(key=lambda r: (-r["late_before"] * r["late_rate"], -r["late_after"], r["due"], r["id"]))
    uncovered = []
    for p, part in plant.parts.items():
        need = sum(o.needs.get(p, 0) for o in plant.waiting())
        short = need - plant.stock[p] - sum(x.qty for x in plant.pos if x.part == p) - buys.get(p, 0)
        if short > 0:
            uncovered.append({"part": part.id, "name": part.name, "supplier": supplier[p], "short": clean(short), "lead": part.lead, "expected": when(proj.fresh[p])})
    spend = sum(d["cost"] for d in decisions)
    return {"ok": True, "problems": [], "notes": checks.lines(False), "date": plant.base, "open": len(orders), "late_before": sum(o["late_before"] > 0 for o in orders), "late_after": sum(o["late_after"] > 0 for o in orders),
            "cost_before": round(cost0, 2), "cost_after": round(cost1, 2), "spend": round(spend, 2), "saves": round(cost0 - cost1 - spend, 2), "decisions": decisions, "orders": orders, "sequence": sequence, "uncovered": uncovered}


def report(r):
    """The plan as an Excel workbook."""
    head, m, d = lambda *h: [(x, "head") for x in h], lambda v: (v, "money"), lambda v: (v, "date")
    row = {o["id"]: o for o in r["orders"]}
    todo = [[("Shortage plan", "title")], [("Plan date", "bold"), None, d(r["date"])],
            [("Late charges if nothing changes", "bold"), None, m(r["cost_before"])], [("Late charges with this plan", "bold"), None, m(r["cost_after"])], [("Rush and distributor fees", "bold"), None, m(r["spend"])], [],
            head("No.", "What to do", "Purchase order", "Part", "Supplier", "Quantity", "Expected by", "Cost", "Late charges avoided", "Why", "Done")]
    for n, x in enumerate(r["decisions"], 1):
        for i, s in enumerate(x["steps"]):
            what = x["title"] if s["part"] is None else f"{s['do']}: {s['name']}"
            todo.append([n, (what, "wrap"), s["ref"], s["part"], s["supplier"], s["qty"], d(s["by"]), m(s["cost"]), m(x["avoids"]) if i == 0 else None, (x["reason"] if i == 0 else "Needed together with the line above.", "wrap"), None])
    if not r["decisions"]:
        todo.append([None, ("Nothing to do. No change found costs less than it saves." if r["cost_before"] else "Nothing to do. Every order is expected on time.", "wrap")])
    orders = [head("Order", "Product", "Quantity", "Due", "Finish if nothing changes", "Days late", "Finish with this plan", "Days late", "Late charge per day", "Waiting for", "Part", "Part expected", "Coming from")]
    for o in r["orders"]:
        orders.append([o["id"], o["product"], o["qty"], d(o["due"]), d(o["before"]), o["late_before"], d(o["after"]), o["late_after"], m(o["late_rate"]), o["waiting_for"] or ("Assembly time" if o["late_before"] else None), o["part"], d(o["expected"]), o["from"]])
    build = [head("Build", "Order", "Product", "Quantity", "All parts by", "Finish", "Due", "Days late")]
    build += [[i, x, row[x]["product"], row[x]["qty"], d(row[x]["ready"]), d(row[x]["after"]), d(row[x]["due"]), row[x]["late_after"]] for i, x in enumerate(r["sequence"], 1)]
    sheets = [("Do today", [8, 46, 18, 16, 22, 10, 18, 11, 14, 80, 8], todo), ("Orders", [16, 26, 10, 18, 18, 8, 18, 8, 12, 26, 14, 18, 18], orders), ("Build order", [8, 16, 26, 10, 18, 18, 18, 10], build)]
    if r["uncovered"]:
        sheets.append(("Not on order yet", [16, 30, 22, 12, 14, 18], [head("Part", "Description", "Supplier", "Short by", "Lead time (working days)", "Expected if ordered today")] + [[u["part"], u["name"], u["supplier"], u["short"], u["lead"], d(u["expected"])] for u in r["uncovered"]]))
    sheets.append(("Check your data", [34, 110], [head("Where", "What to check")] + [[(n["where"], "wrap"), (n["what"], "wrap")] for n in r["notes"] or [{"where": "", "what": "Nothing to check."}]]))
    return excel.write(sheets)


def run(data: bytes, today: str | None = None):
    """What the page calls: a plain dict, dates in words, and the finished workbook as base64."""
    r = analyse(bytes(data), dt.date.fromisoformat(today) if today else None)
    if not r["ok"]:
        return r
    base, book = r["date"], base64.b64encode(report(r)).decode()

    def plain(v):
        if isinstance(v, dt.date):
            return show(v, base)
        return {k: plain(x) for k, x in v.items()} if isinstance(v, dict) else [plain(x) for x in v] if isinstance(v, list) else v
    return {**plain(r), "file": f"Shortage plan {base.isoformat()}.xlsx", "report": book}
