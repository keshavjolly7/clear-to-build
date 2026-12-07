"""Runs the same simulated plant under different policies and compares what each one cost."""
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
TEST = range(5000, 5200)          # and reported here: these plants are never used for tuning

SCENARIOS = {
    "Typical": {},
    "Reliable suppliers": {"slip_scale": 0.5},
    "Unreliable suppliers": {"slip_scale": 1.5},
    "Lean stock": {"safety_days": 4.0},
    "Late delivery costs half": {"late_rates": (0.005, 0.01, 0.02)},
    "Rushing costs double": {"rush_fixed": 300.0, "rush_share": 0.16, "spot_fixed": 150.0, "spot_premium": 0.80},
    "Assembly nearly full": {"hours_per_day": 24.5},
}


def make(policy):
    name, *args = policy
    return {"agent": lambda m=1.5: agent_policy(Settings(margin=m)), "fixed_order": lambda m: agent_policy(Settings(margin=m, resequence=False)),
            "next_day": lambda m: agent_policy(Settings(margin=m), approval_days=1), "wait": wait_policy, "rush": rush_policy, "careful": rush_policy}[name](*args)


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
            "actions": (plant.actions - acts0) / weeks, "lines": lines / weeks, "seconds": spent / DAYS}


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


def tune(pool):
    """Give the usual practice and the agent the same chance to be set up well, on plants not used for the result."""
    rush = [("rush", w, r) for w in (2, 4, 6, 8, 10, 12, 15, 20) for r in (True, False)]
    wait = [("wait", r) for r in (True, False)]
    careful = [("careful", w, True, k) for w in (6, 8, 10, 12, 15, 20) for k in (0.5, 1.0, 1.5, 2.5)]
    agent = [("agent", m) for m in (1.0, 1.25, 1.5, 2.0, 3.0)]
    res = {p: summarise(v)["total"] for p, v in sweep(pool, rush + wait + careful + agent, TUNE, {}).items()}
    pick = lambda group: min(group, key=res.get)
    return {"wait": pick(wait), "rush": pick(rush), "careful": pick(careful), "agent": pick(agent)}, res


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tune-only", action="store_true")
    ap.add_argument("--out", default=str(pathlib.Path(__file__).parent.parent / "results" / "results.json"))
    a = ap.parse_args()
    t0 = time.time()
    with ProcessPoolExecutor() as pool:
        chosen, scores = tune(pool)
        for p, v in sorted(scores.items(), key=lambda x: x[1]):
            print(f"  tuning  {str(p):26} ${v:,.0f} a week")
        print("chosen:", chosen)
        if a.tune_only:
            return
        out = {"chosen": {k: list(v) for k, v in chosen.items()}, "plants": len(TEST), "weeks": DAYS // 5, "scenarios": {}}
        for name, cfg in SCENARIOS.items():
            res = sweep(pool, list(chosen.values()), TEST, cfg)
            rows = {k: res[p] for k, p in chosen.items()}
            out["scenarios"][name] = {**{k: summarise(v) for k, v in rows.items()},
                                      "vs_careful": compare(rows["careful"], rows["agent"]), "vs_rush": compare(rows["rush"], rows["agent"]), "vs_wait": compare(rows["wait"], rows["agent"])}
            r = out["scenarios"][name]
            print(f"{name:26}", *(f"{k} ${r[k]['total']:,.0f} {r[k]['on_time']:.1%}" for k in chosen), f"| vs rush {r['vs_rush']['share']:.0%}, vs careful {r['vs_careful']['share']:.0%}, cheaper than careful in {r['vs_careful']['wins']:.0%}")
            if name == "Typical":
                m = chosen["agent"][1]
                extra = sweep(pool, [("fixed_order", m), ("next_day", m)], TEST, cfg)
                for (kind, _), v in extra.items():
                    out[kind] = {**summarise(v), "vs_careful": compare(rows["careful"], v), "vs_rush": compare(rows["rush"], v)}
                    print(f"  {kind}: ${out[kind]['total']:,.0f}, saves {out[kind]['vs_rush']['share']:.0%} vs rush")
                out["per_plant"] = {k: [round(x["total"]) for x in v] for k, v in rows.items()}
    pathlib.Path(a.out).parent.mkdir(exist_ok=True)
    pathlib.Path(a.out).write_text(json.dumps(out, indent=1))
    print(f"wrote {a.out} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
