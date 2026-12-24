# Clear to Build

A deterministic decision engine for part shortages, with a grounded AI copilot. Math decides, AI explains, humans approve.

The planner is greedy local search: it projects finish dates, tries a better build order, and keeps a rush or distributor buy only when the late charges avoided clearly exceed the fee. The chat can look those figures up and suggest a fix. It cannot approve one.

**In a simulated plant with assumed costs, part shortages cost 26% less than with usual practice.** That is $395 a week against $534, so it saves $139 a week in a plant that sells about $56,000 a week. The trade-off is on-time delivery: 91.3% of orders, against 92.4%. These are averages over 200 simulated plants, each run for 24 weeks. Reproduce with `python -m ctb.benchmark`. The figures live in `results/results.json`.

> The plant is simulated. Its prices, lead times, late charges and supplier delays are assumptions, not a company's records.

**[Open it in your browser](https://keshavjolly7.github.io/clear-to-build/)**. There's nothing to install. You can:

- step through the simulated plant, as a recording
- [plan your own orders from an Excel file](https://keshavjolly7.github.io/clear-to-build/#yours), or try the sample file

![The app on a morning with two decisions to approve](docs/today.png)

## The problem

A plant that builds conveyors to order can't start an order until every part is in. When parts run late, planners work through a shortage report and often pay to rush whatever is short. That spends money on parts that weren't holding up anything important, and misses cheaper fixes such as swapping two orders.

Each morning the decision engine works out when every open order will finish, what lateness will cost, and whether any fix costs less than it saves. It can suggest three things:

- a different build order, which is free
- rushing a purchase order
- buying a few parts from a distributor at a higher price

A person approves or turns down each one. Nothing is bought, rushed or moved without that.

## Plan your own orders

The **Your data** page reads an Excel workbook and shows which orders will ship late, which part holds each one up, and which fixes cost less than they save. You can download the plan as an Excel file.

![The plan made from the sample file](docs/yours.png)

Start from [the sample file](docs/sample-orders.xlsx). It has sheets for orders, parts, purchase orders, bills of material, supplier history and settings. Common SAP headings, such as *Material*, *Unrestricted* and *Basic finish date*, work too.

- **Your file isn't uploaded.** The website runs the Python planning code inside your browser, using [Pyodide](https://pyodide.org). It downloads about 6 MB the first time.
- **It's the planner that was tested.** An automated test turns more than 200 simulated mornings into workbooks, reads them back, and checks that every decision and date matches. The same code runs in the browser.
- **It won't guess.** If a cell can't be read or a part is missing, it names the row and makes no plan. Smaller gaps are filled with a stated assumption.

Limits: up to 300 orders, Monday to Friday with no holidays, one pool of assembly hours, and one level of bill of material. The 26% comes from simulated plants, so don't expect the same figure from your own data. Check each change before you act on it.

### Data-center long-lead equipment

[The data-center sample](docs/sample-datacenter.xlsx) is a **synthetic** hall fit-out: 24 packages waiting on switchgear, chillers, generators, UPS, busway and related gear. Lead times run from about 10 to 36 weeks. Nothing in that file is a real project record.

On the Your data page, choose that file, or run it locally:

```
python -m ctb.datacenter
```

Then open `docs/sample-datacenter.xlsx` on the Your data page. Keep the sheet names. The Settings sheet sets **Plan orders due within** to 200 working days, because the default of 30 would drop these long-lead packages. Most of this equipment is not stocked by a distributor, so the paid fix is usually a rush, and a change of install order is free.

The 26% headline is from the simulated conveyor plants. This workbook is a planning example, not a second benchmark.

## Run it on your computer

This adds approvals, the live simulation and the AI chat. You need Python 3.11 or newer. On Windows, double-click `Start Clear to Build.bat`. On any system:

```
python -m ctb.server --open
```

The app opens at http://127.0.0.1:8790 and is only reachable from your own computer.

- **Today**: decisions to approve, orders at risk, and the running cost against an identical plant run the usual way.
- **Your data**: plan your own orders from an Excel file. The file stays on your computer.
- **Results**: the full test, including where the planner does worse.

### Turn on the chat (optional)

The chat answers questions such as "what if we rush PO-1036?". It works with a Gemini or a Claude API key. The decisions and the results don't use it.

1. Get a key. Google offers free use of Gemini up to a limit: https://aistudio.google.com/apikey
2. Copy `.env.example` to `.env`, paste the key after `GEMINI_API_KEY=`, and save.
3. Reload the page.

For Claude, fill in `ANTHROPIC_API_KEY=` instead and run `pip install -r requirements.txt`. Claude charges for each question. If both keys are there, the app uses Gemini. If one Gemini model is busy, the app tries the next.

On Gemini's free tier, Google may use what you send to improve its products. The plant here is made up, so that's fine for the demo. Don't use the free tier with a real company's data.

The AI picks what to look up. Every figure comes from the planning code, and the app flags any figure in an answer that wasn't in what it looked up. The AI can add an idea to the approval list but can't approve it. With Claude, a declined question may fall back to another Claude model.

## Results

![Cost per week in eight situations, usual practice against the planner](docs/results.png)

Cost per week: late charges plus rush and distributor fees.

| Situation | Wait for parts | Rush whatever is short | Rush only when it looks worth it | Planner | Planner vs the cheapest other way | On time: cheapest other way | On time: planner |
|---|---|---|---|---|---|---|---|
| Typical | $1,633 | $534 | $554 | **$395** | 26% less | 92.4% | 91.3% |
| Reliable suppliers | $1,031 | $400 | $419 | **$298** | 26% less | 93.8% | 92.6% |
| Unreliable suppliers | $2,211 | $659 | $675 | **$484** | 27% less | 91.4% | 89.6% |
| Lean stock | $2,900 | $882 | $907 | **$647** | 27% less | 88.6% | 86.2% |
| Late delivery costs half | $816 | $414 | $408 | **$287** | 30% less | 88.8% | 87.2% |
| Late delivery costs a tenth | $163 | $304 | $131 | **$100** | 24% less | 74.1% | 78.6% |
| Rushing costs double | $1,633 | $828 | $816 | **$560** | 31% less | 88.8% | 88.0% |
| Assembly nearly full | $2,805 | $1,235 | $1,279 | **$929** | 25% less | 78.0% | 80.7% |

"Usual practice" means the cheapest of the three other ways in each situation.

**How the test stays fair**

- Every way of working faces the same customers, orders and supplier delays.
- The planner and usual practice know the same things: promised dates, dates suppliers have confirmed, and how late each supplier has been before. Automated tests change the real arrival dates and check that neither one reacts.
- All settings were chosen on 40 plants. The results come from 200 others. Usual practice is set up again for each situation. The planner keeps one setting throughout.
- The plant in the app was picked because its saving over 8 weeks was closest to the middle of 100 plants. The planner cost less in 77 of those and more in 20.

**Correction.** The first version of this test showed 34%. It let the planner use each supplier's past lateness, while usual practice trusted the promised dates. I gave usual practice the same information, let it choose from more setups, and tested again on 200 new plants. The planner did not change.

Run the full test with `python -m ctb.benchmark` (about half an hour on a 20-core computer). That writes `results/results.json`.

### Quick smoke check

The full 200-plant test is the headline. To check that the benchmark still runs:

```
python -m ctb.benchmark --quick
```

That uses 20 of the same test plants, the Typical situation, and the settings already chosen in the full test. It writes `results/results-quick.json` in well under a minute. Those 20-plant figures are a smoke check, not the headline.

## SQL KPIs

The practice ERP in `ctb/erp.py` is SQLite. The `sql/` folder has production-style queries for OTIF, shortage root cause, ABC-XYZ, open PO aging, supplier lateness, and stock against open demand. They do not read the hidden arrival-date table.

```
python -m ctb.kpis
```

That writes `results/sql-kpis.json`. `python -m unittest tests.test_all` also executes every query.

## Limitations

- **Scale.** The simulated plant has 5 products and 11 parts. The Excel planner accepts up to 300 orders and one level of bill of material. A real factory or data-center job has more parts, more levels, calendars, and competing resources.
- **Late-penalty assumption.** The assumed late charge is 1% to 4% of an order's value per working day, which may be high for some contracts. At a tenth of that charge, the saving shrinks to $31 a week (95% range $26 to $36) on the same 200 plants. See the "Late delivery costs a tenth" row and `results/results.json`.
- **The search is greedy.** It looks at a better build order, then the best remaining rush or distributor buy, a few times each morning. It does not solve a full schedule.
- **On-time delivery can fall.** The planner cost less in 77.5% of the typical plants, not all of them. The average saving was $139 a week (95% range $104 to $173). It shipped fewer orders on time than usual practice in 6 of the 8 situations, because it accepts a late order when the fix costs more.
- **Other measured limits.** If approval takes a day, the cost rises from $395 to $440 a week. Without changing the build order, the cost is $456 a week. No claim is made about hours saved. That wasn't measured.

At production scale I would keep the same approval rule and replace the greedy search with a CP-SAT or MILP model: finite capacity, multi-level BOM, calendars, and a hard cap on rush spend. The AI would still only explain figures the solver returned.

## How it works

| File | What it does |
|---|---|
| `ctb/plant.py` | The simulated plant: 5 products, 11 parts, 6 suppliers, assembly hours, late charges |
| `ctb/agent.py` | Deterministic planner: projects every order's finish date, searches for fixes, and explains each one |
| `ctb/benchmark.py` | Chooses settings, then tests on plants not used for choosing. `--quick` is a 20-plant smoke check |
| `ctb/erp.py` | A practice ERP in SQLite, with tables modelled on ERPNext's documents. It isn't connected to ERPNext |
| `sql/` | KPI queries against that SQLite schema |
| `ctb/kpis.py` | Runs those queries and writes `results/sql-kpis.json` |
| `ctb/service.py` | Approvals and the comparison plant |
| `ctb/yourdata.py` | Turns a workbook into orders, stock and purchase orders, checks it, and writes the plan |
| `ctb/excel.py` | Reads and writes `.xlsx` files using only the Python standard library |
| `ctb/sample.py` | Makes the conveyor sample file from a simulated morning |
| `ctb/datacenter.py` | Makes the synthetic data-center long-lead sample |
| `ctb/assistant.py` | The grounded AI copilot (Gemini or Claude) and its look-ups |
| `ctb/server.py`, `web/index.html` | The local app |
| `ctb/demo.py` | Builds the website, `docs/index.html` |

Run the tests with `python -m unittest tests.test_all`.

## Using it with a real plant

Put your real late charges and rush fees in the Settings sheet first, because the advice depends on them. Then run it beside the planner for a few weeks without acting on it, and compare.
