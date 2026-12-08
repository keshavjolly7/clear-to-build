# Clear to Build

An agent that decides what to do when parts are late: which customer orders to build first, which rush fees are worth paying, and which late deliveries to accept.

**In simulation, part shortages cost 34% less than with usual practice** ($416 a week against $632), and on-time orders went from 89.8% to 91.1%. That is the average over 200 simulated plants, each run for 24 weeks.

> The plant is simulated. Its prices, lead times and supplier delays are assumptions, not a company's records.

**[Try the demo in your browser](https://keshavjolly7.github.io/clear-to-build/)**. It replays a recorded run, with nothing to install.

![The app on a morning with three decisions to approve](docs/today.png)

## The problem

A plant that builds conveyors to order can't start an order until every part is in. When parts run late, planners work through a shortage report and often pay to rush whatever is short. That spends money on parts that weren't holding up anything important, and misses cheaper fixes such as swapping two orders.

Each morning the agent works out when every open order will finish, what lateness will cost, and whether any fix costs less than it saves. It can suggest three things:

- a different build order, which is free
- rushing a purchase order
- buying a few parts from a distributor at a higher price

A person approves or turns down each one. Nothing is bought, rushed or moved without that.

## Run it

You need Python 3.11 or newer. On Windows, double-click `Start Clear to Build.bat`. On any system:

```
python -m ctb.server --open
```

The app opens at http://127.0.0.1:8790 and is only reachable from your own computer.

- **Today**: decisions to approve, orders at risk, and the running cost against an identical plant run the usual way.
- **Results**: the full test, including where the agent does worse.
- **Time yourself**: plan five shortage mornings by hand against the clock, then compare your time and cost with the agent's.

### Turn on the chat (optional)

The chat answers questions such as "what if we rush PO-1072?". It works with a Gemini or a Claude API key. The decisions and the results don't use it.

1. Get a key. Google offers free use of Gemini up to a limit: https://aistudio.google.com/apikey
2. Copy `.env.example` to `.env`, paste the key after `GEMINI_API_KEY=`, and save.
3. Reload the page.

For Claude, fill in `ANTHROPIC_API_KEY=` instead and run `pip install -r requirements.txt`. Claude charges for each question. If both keys are there, the app uses Gemini. If one Gemini model is busy, the app tries the next.

On Gemini's free tier, Google may use what you send to improve its products. The plant here is made up, so that's fine for the demo. Don't use the free tier with a real company's data.

The AI picks what to look up. Every figure comes from the planning code, and the app flags any figure in an answer that wasn't in what it looked up. The AI can add an idea to the approval list but can't approve it. With Claude, a declined question may fall back to another Claude model.

## Results

![Cost per week in seven situations, usual practice against the agent](docs/results.png)

Cost per week: late charges plus rush and distributor fees.

| Situation | Wait for parts | Rush whatever is short | Rush only when it looks worth it | Agent | Agent vs rushing |
|---|---|---|---|---|---|
| Typical | $1,658 | $632 | $665 | **$416** | 34% less |
| Reliable suppliers | $1,066 | $449 | $457 | **$308** | 31% less |
| Unreliable suppliers | $2,238 | $786 | $835 | **$510** | 35% less |
| Lean stock | $2,942 | $958 | $996 | **$650** | 32% less |
| Late delivery costs half | $829 | $450 | $455 | **$302** | 33% less |
| Rushing costs double | $1,658 | $901 | $909 | **$590** | 35% less |
| Assembly nearly full | $2,965 | $1,563 | $1,687 | **$1,000** | 36% less |

"Usual practice" means rushing whatever is short, because it was the cheapest of the three usual ways in the final test.

**Limits**

- The agent cost less in 84.5% of the typical plants, not all of them. The average saving was $216 a week (95% range $177 to $255).
- When lateness is cheap or rushing is expensive, it ships fewer orders on time than rushing does. It accepts a late order when the fix costs more.
- If approval takes a day, the cost rises from $416 to $463 a week.
- Without changing the build order, the cost is $483 a week.
- No claim is made about hours saved. "Time yourself" is there to measure that.

**How the test stays fair**

- Every way of working faces the same customers, orders and supplier delays.
- The agent sees only promised dates, dates suppliers have confirmed, and past deliveries. An automated test changes the real arrival dates and checks that the plan stays the same.
- All settings, including those for usual practice, were chosen on 40 plants. The results come from 200 others.
- The plant in the app was picked because its saving over 8 weeks was closest to the middle of 100 plants. The agent cost less in 72 of those and more in 23.

Run it again with `python -m ctb.benchmark` (about 3 minutes on a 20-core computer).

## How it works

| File | What it does |
|---|---|
| `ctb/plant.py` | The simulated plant: 5 products, 11 parts, 6 suppliers, assembly hours, late charges |
| `ctb/agent.py` | Projects every order's finish date, searches for fixes, and explains each one |
| `ctb/benchmark.py` | Chooses settings, then tests on plants not used for choosing |
| `ctb/erp.py` | A practice ERP in SQLite, with tables modelled on ERPNext's documents. It isn't connected to ERPNext |
| `ctb/service.py` | Approvals, the comparison plant, and the timed test |
| `ctb/assistant.py` | The AI chat (Gemini or Claude) and its look-ups |
| `ctb/server.py`, `web/index.html` | The local app |
| `ctb/demo.py` | Builds the recorded demo page, `docs/index.html` |

Run the tests with `python -m unittest tests.test_all`.

## Using it with a real plant

It would need stock, bills of material, work orders, purchase orders and delivery history from the ERP, plus the plant's real late charges and rush fees. Start by running it beside the planner without acting on it, and compare.
