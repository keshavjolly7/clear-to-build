"""Builds the shareable demo: one self-contained page that replays a recorded run.

    python -m ctb.demo            record the plant and write demo/clear-to-build-demo.html
    python -m ctb.demo --pick     show how the plant was picked (the middle one of 100, by saving)
"""
from __future__ import annotations

import json
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor

from .service import ROOT, SEED, Service

DAYS = 40


def saving(seed, days=DAYS):
    s = Service(":memory:", seed)
    for _ in range(days):
        s.approve_all()
        s.next_day()
    return s.twin.total() - s.live.total()


def pick():
    with ProcessPoolExecutor() as pool:
        found = dict(zip(range(1, 101), pool.map(saving, range(1, 101))))
    middle = statistics.median(found.values())
    best = min(found, key=lambda k: (abs(found[k] - middle), k))
    print(f"Saving over {DAYS} days on plants 1-100: middle ${middle:,.0f}, average ${statistics.mean(found.values()):,.0f}, "
          f"agent cheaper in {sum(v > 0 for v in found.values())}, dearer in {sum(v < 0 for v in found.values())}. Closest to the middle: plant {best} (${found[best]:,.0f}).")
    return best


def record():
    s, states = Service(":memory:", SEED), []
    keep = lambda: states.append({**s.state(), "assistant": None})
    for _ in range(DAYS):
        keep()
        while rows := s.decisions():
            s.decide(rows[0]["id"], True, rows[0]["title"])
            keep()
        s.next_day()
    keep()
    while rows := s.decisions():
        s.decide(rows[0]["id"], True, rows[0]["title"])
        keep()
    return states


def main():
    if "--pick" in sys.argv:
        return pick()
    results = json.loads((ROOT / "results" / "results.json").read_text())
    results.pop("per_plant", None)
    data = json.dumps({"states": record(), "results": results}, separators=(",", ":")).replace("</", "<" + chr(92) + "/")
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert page.count("/*DEMO*/") == 1
    out = ROOT / "demo" / "clear-to-build-demo.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page.replace("/*DEMO*/", "window.DEMO=" + data), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
