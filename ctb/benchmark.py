"""Runs the same simulated plant under different policies and compares what each one cost.

    python -m ctb.benchmark           full 200-plant test, writes results/results.json
    python -m ctb.benchmark --quick   20-plant smoke check, writes results/results-quick.json
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import statistics as st
import time
from concurrent.futures import ProcessPoolExecutor

from .agent import Settings, agent_policy, rush_policy, shortage_lines, wait_policy
from .plant import Config, Plant

WARMUP, DAYS = 60, 120            # 60 days to fill the plant, then 24 working weeks measured
TUNE = range(1000, 1040)          # settings are chosen here
TEST = range(8000, 8200)          # and reported here: these plants were not used for anything before this test

SCENARIOS = {
    "Typical": {},
    "Reliable suppliers": {"slip_scale": 0.5},
    "Unreliable suppliers": {"slip_scale": 1.5},
    "Lean stock": {"safety_days": 4.0},
    "Late delivery costs half": {"late_rates": (0.005, 0.01, 0.02)},
    "Late delivery costs a tenth": {"late_rates": (0.001, 0.002, 0.004)},
    "Rushing costs double": {"rush_fixed": 300.0, "rush_share": 0.16, "spot_fixed": 150.0, "spot_premium": 0.80},
    "Assembly nearly full": {"hours_per_day": 24.5},
}


def make(policy):
    name, *args = policy
    return {"agent": lambda m=1.5: agent_policy(Settings(margin=m)), "fixed_order": lambda m: agent_policy(Settings(margin=m, resequence=False)),
            "next_day": lambda m: agent_policy(Settings(margin=m), approval_days=1), "wait": wait_policy, "rush": rush_policy, "careful": rush_policy,
            "trusting": lambda w: rush_policy(w, trusting=True)}[name](*args)


def run(job):
    policy, seed, cfg = job
    plant, decide, spent, lines = Plant(seed, Config(**cfg)), make(policy), 0.0, 0
    for d in range(WARMUP + DAYS):
        if d == WARMUP:
            cost0, acts0, spent, lines = dict(plant.cost), plant.actions, 0.0, 0
        plant.morning()
        lines += shortage_lines(plant)
        t = time.perf_counter()
        reserve = decide(plant)
        spent += time.perf_counter() - t
        plant.afternoon(reserve)
    weeks = DAYS / 5
    done = [o for o in plant.shipped if o.due >= WARMUP and o.due < WARMUP + DAYS - 1]
    open_late = [o for o in plant.orders if WARMUP <= o.due < WARMUP + DAYS - 1]
    c = {k: (plant.cost[k] - cost0[k]) / weeks for k in plant.cost}
    return {"total": sum(c.values()), **c, "on_time": sum(o.finished <= o.due for o in done) / max(1, len(done) + len(open_late)),
            "sales": sum(o.value for o in plant.shipped if o.finished >= WARMUP) / weeks, "actions": (plant.actions - acts0) / weeks, "lines": lines / weeks, "seconds": spent / DAYS}


def summarise(rows):
    return {k: st.mean(r[k] for r in rows) for k in rows[0]}


def compare(a, b):
    """Average paired saving of b over a, with a 95% interval, and how often b was cheaper."""
    d = [x["total"] - y["total"] for x, y in zip(a, b)]
    m, half = st.mean(d), 1.96 * st.stdev(d) / math.sqrt(len(d))
    return {"saving": m, "low": m - half, "high": m + half, "share": m / st.mean(x["total"] for x in a), "wins": sum(v > 0 for v in d) / len(d)}


def sweep(pool, policies, seeds, cfg):
    jobs = [(p, s, cfg) for p in policies for s in seeds]
    res = list(pool.map(run, jobs, chunksize=4))
    n = len(seeds)
    return {p: res[i * n:(i + 1) * n] for i, p in enumerate(policies)}


WINDOWS, CHECKS, FIRST = (4, 7, 10, 15, 20, 30), (0.5, 1.0, 2.0, 4.0), ("due", "urgent")
USUAL = {                         # three ways planners work without the decision engine, each with the setups it may choose from
    "wait": [("wait", r) for r in (True, False)],
    "rush": [("rush", w, None, f) for w in WINDOWS for f in FIRST],
    "careful": [("careful", w, c, f) for w in WINDOWS for c in CHECKS for f in FIRST],
}
AGENT = [("agent", m) for m in (1.0, 1.25, 1.5, 2.0, 3.0)]
TRUSTING = [("trusting", w) for w in WINDOWS]
# Settings already chosen on the 40 tuning plants in the full test. The smoke check reuses them.
QUICK_TEST = range(8000, 8020)    # 20 of the 200 headline plants
QUICK_CHOSEN = {"wait": ("wait", True), "rush": ("rush", 15, None, "due"),
                "careful": ("careful", 10, 4.0, "due"), "agent": ("agent", 1.0)}
RESULTS = pathlib.Path(__file__).parent.parent / "results"
FULL_OUT, QUICK_OUT = RESULTS / "results.json", RESULTS / "results-quick.json"


def best(pool, groups, cfg):
    """The cheapest setup in each group, chosen on the tuning plants."""
    res = {p: summarise(v)["total"] for p, v in sweep(pool, [p for g in groups.values() for p in g], TUNE, cfg).items()}
    return {k: min(g, key=res.get) for k, g in groups.items()}


def quick(pool, out_path):
    """Typical plant only, 20 seeds, published settings. A smoke check, not the headline."""
    chosen = dict(QUICK_CHOSEN)
    res = sweep(pool, list(chosen.values()), QUICK_TEST, {})
    rows = {k: res[p] for k, p in chosen.items()}
    r = {k: summarise(v) for k, v in rows.items()}
    usual = min(USUAL, key=lambda k: r[k]["total"])
    r.update(chosen={k: list(v) for k, v in chosen.items()}, usual=usual, vs_usual=compare(rows[usual], rows["agent"]))
    out = {"smoke_check": True, "headline": False,
           "note": "Smoke check on 20 plants with the settings already chosen in the full test. Not the headline result.",
           "plants": len(QUICK_TEST), "weeks": DAYS // 5, "seeds": [QUICK_TEST.start, QUICK_TEST.stop - 1],
           "scenarios": {"Typical": r},
           "per_plant": {"usual": [round(x["total"]) for x in rows[usual]], "agent": [round(x["total"]) for x in rows["agent"]]}}
    print(f"{'Typical (quick)':28}", *(f"{k} ${r[k]['total']:,.0f} {r[k]['on_time']:.1%}" for k in chosen),
          f"| vs {usual} {chosen[usual][1:]}: {r['vs_usual']['share']:.0%} less, cheaper in {r['vs_usual']['wins']:.1%}", flush=True)
    print("smoke check only: 20 plants, not the 200-plant headline in results/results.json", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=None)
    ap.add_argument("--quick", action="store_true", help="Smoke check on 20 plants. Writes results/results-quick.json. Not the headline.")
    a = ap.parse_args()
    out_path = pathlib.Path(a.out) if a.out else (QUICK_OUT if a.quick else FULL_OUT)
    t0 = time.time()
    with ProcessPoolExecutor() as pool:
        if a.quick:
            out = quick(pool, out_path)
        else:
            tuned = best(pool, {"agent": AGENT, "trusting": TRUSTING}, {})
            agent, m = tuned["agent"], tuned["agent"][1]
            print("chosen on the typical plant and kept for every situation:", agent)
            out = {"plants": len(TEST), "weeks": DAYS // 5, "scenarios": {}}
            for name, cfg in SCENARIOS.items():
                # the usual ways are set up again for each situation, as a planner there would do. The decision engine is not.
                chosen = {**best(pool, USUAL, cfg), "agent": agent}
                res = sweep(pool, list(chosen.values()), TEST, cfg)
                rows = {k: res[p] for k, p in chosen.items()}
                r = {k: summarise(v) for k, v in rows.items()}
                usual = min(USUAL, key=lambda k: r[k]["total"])          # measured against the cheapest of the three
                r.update(chosen={k: list(v) for k, v in chosen.items()}, usual=usual, vs_usual=compare(rows[usual], rows["agent"]))
                out["scenarios"][name] = r
                print(f"{name:28}", *(f"{k} ${r[k]['total']:,.0f} {r[k]['on_time']:.1%}" for k in chosen),
                      f"| vs {usual} {chosen[usual][1:]}: {r['vs_usual']['share']:.0%} less, cheaper in {r['vs_usual']['wins']:.1%}", flush=True)
                if name == "Typical":
                    extra = sweep(pool, [("fixed_order", m), ("next_day", m), tuned["trusting"]], TEST, cfg)
                    for (kind, _), v in extra.items():
                        out[kind] = summarise(v)
                        print(f"  {kind}: ${out[kind]['total']:,.0f}", flush=True)
                    out["trusting"]["agent_saves"] = compare(extra[tuned["trusting"]], rows["agent"])["share"]
                    out["per_plant"] = {"usual": [round(x["total"]) for x in rows[usual]], "agent": [round(x["total"]) for x in rows["agent"]]}
    out_path.parent.mkdir(exist_ok=True)
    out_path.write_text(json.dumps(out, indent=1))
    print(f"wrote {out_path.name} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
