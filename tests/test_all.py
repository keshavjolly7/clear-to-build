import base64
import datetime as dt
import io
import json
import pathlib
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from unittest import mock

from ctb import assistant, datacenter, demo, excel, kpis, server, yourdata
from ctb.agent import agent_policy, execute, plan, rush_policy, wait_policy
from ctb.benchmark import QUICK_OUT, compare
from ctb.plant import PARTS, Plant
from ctb.sample import DATE, PATH, morning, workbook
from ctb.service import ROOT, Service


def run(seed, days, policy):
    p = Plant(seed)
    for _ in range(days):
        p.morning()
        p.afternoon(policy(p))
    return p


def facts(p):
    return (p.day, p.stock, p.cost, p.sequence, [(x.id, x.arrives, x.known, x.kind) for x in p.pos],
            [(o.id, o.hours_left, o.started, o.finished) for o in p.orders + p.shipped], p.slips, p.actions, p.counter)


class PlantTest(unittest.TestCase):
    def test_same_seed_same_result(self):
        self.assertEqual(facts(run(7, 90, agent_policy())), facts(run(7, 90, agent_policy())))

    def test_every_policy_faces_the_same_customers(self):
        runs = [run(11, 90, p) for p in (agent_policy(), wait_policy(True), rush_policy(20))]
        orders = [sorted((o.id, o.product, o.qty, o.due, o.value) for o in r.orders + r.shipped) for r in runs]
        self.assertEqual(orders[0], orders[1])
        self.assertEqual(orders[0], orders[2])

    def test_stock_never_negative_and_late_cost_adds_up(self):
        p, policy = Plant(13), agent_policy()
        for _ in range(120):
            p.morning()
            p.afternoon(policy(p))
            self.assertTrue(all(v >= 0 for v in p.stock.values()))
        expected = sum(max(0, o.finished - o.due) * o.late_rate for o in p.shipped) + sum(max(0, p.day - 1 - o.due) * o.late_rate for o in p.orders)
        self.assertAlmostEqual(p.cost["late"], expected, delta=0.01)


class AgentTest(unittest.TestCase):
    def mornings(self, seed=21):
        usual, p = rush_policy(20), Plant(seed)
        for d in range(150):
            p.morning()
            if d > 40:
                yield p
            p.afternoon(usual(p))

    def test_plan_ignores_hidden_arrival_dates(self):
        """Change the real delivery dates of everything the suppliers have not confirmed: the plan must not move."""
        seen = 0
        for p in self.mornings():
            q = p.clone()
            for i, x in enumerate(q.pos):
                x.arrives += 3 + i % 9
            a, b = plan(p), plan(q)
            self.assertEqual([(d.steps, d.cost) for d in a[0]], [(d.steps, d.cost) for d in b[0]])
            seen += len(a[0])
        self.assertGreater(seen, 10)

    def test_usual_practice_knows_what_the_agent_knows(self):
        """It must not see hidden dates either, and it must use how late each supplier has been."""
        did = lambda p, policy: (policy(p), p.sequence, [(x.id, x.kind) for x in p.pos], p.cost["rush"] + p.cost["spot"])[1:]
        for policy in (rush_policy(15), rush_policy(15, 2.0, "urgent")):
            moved = 0
            for p in self.mornings(25):
                q, r = p.clone(), p.clone()
                for i, x in enumerate(q.pos):
                    x.arrives += 3 + i % 9
                for s in r.slips:
                    r.slips[s] = [8] * 30
                base = did(p.clone(), policy)
                self.assertEqual(base, did(q, policy))
                moved += base != did(r, policy)
            self.assertGreater(moved, 10)

    def test_planning_changes_nothing(self):
        for p in self.mornings(22):
            before = json.dumps(facts(p), default=str)
            plan(p)
            self.assertEqual(before, json.dumps(facts(p), default=str))

    def test_fees_charged_match_fees_quoted_and_pay_for_themselves(self):
        paid = 0
        for p in self.mornings(23):
            q = p.clone()
            for d in plan(p)[0]:
                before = q.cost["rush"] + q.cost["spot"]
                execute(q, d)
                self.assertAlmostEqual(q.cost["rush"] + q.cost["spot"] - before, d.cost, places=2)
                self.assertGreaterEqual(d.avoids, d.cost)
                paid += d.cost > 0
        self.assertGreater(paid, 3)

    def test_blocked_fixes_are_not_offered_again(self):
        for p in self.mornings(24):
            found = plan(p)[0]
            if found:
                blocked = frozenset("sequence" if s[0] == "sequence" else s[1] for d in found for s in d.steps)
                again = {"sequence" if s[0] == "sequence" else s[1] for d in plan(p, blocked=blocked)[0] for s in d.steps}
                self.assertFalse(again & blocked)

    def test_compare(self):
        c = compare([{"total": 10}, {"total": 20}], [{"total": 5}, {"total": 25}])
        self.assertAlmostEqual(c["saving"], 0)
        self.assertEqual(c["wins"], 0.5)


class WithService(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = pathlib.Path(self.dir.name) / "t.db"
        self.s = Service(self.path)

    def tearDown(self):
        self.s.erp.db.close()
        self.dir.cleanup()


class ServiceTest(WithService):
    def test_opens_on_a_decision_and_spends_nothing_without_approval(self):
        self.assertTrue(self.s.decisions())
        for _ in range(25):
            self.s.next_day()
        self.assertEqual(self.s.live.cost["rush"] + self.s.live.cost["spot"], 0)
        self.assertEqual(self.s.live.actions, 0)

    def test_approve_charges_once_and_stale_clicks_do_nothing(self):
        d = next(x for x in self.s.decisions() if x["cost"])
        self.s.decide(d["id"], True, d["title"])
        spent = self.s.live.total()
        self.assertAlmostEqual(spent, d["cost"], places=2)
        with self.assertRaises(ValueError):
            self.s.decide(d["id"], True, d["title"])
        self.assertEqual(self.s.live.total(), spent)

    def test_what_if_gives_the_reason_from_the_plan(self):
        late = next(o for o in self.s.state()["orders"] if o["late_before"])
        part = next(i for i, x in PARTS.items() if x.name == late["waiting_for"])
        self.assertIn(late["id"], self.s.test_fix([], [{"part": part, "qty": 1}])["reason"])
        held = {o["waiting_for"] for o in self.s.state()["orders"] if o["late_before"]}
        other = next(x.id for x in self.s.live.pos if x.kind == "normal" and PARTS[x.part].name not in held)
        self.assertTrue(self.s.test_fix([other], [])["reason"].startswith("No late order is held up"))

    def test_turned_down_stays_down_today(self):
        for _ in range(12):
            rows = self.s.decisions()
            if not rows:
                break
            self.s.decide(rows[0]["id"], False, rows[0]["title"])
            self.assertNotIn(rows[0]["title"], [r["title"] for r in self.s.decisions()])
        self.assertEqual(self.s.decisions(), [])
        self.assertEqual(self.s.live.total(), 0)

    def test_saved_plant_reloads_and_carries_on_the_same(self):
        for _ in range(8):
            self.s.approve_all()
            self.s.next_day()
        other = Service(self.path)
        self.assertEqual(facts(other.live), facts(self.s.live))
        self.assertEqual(facts(other.twin), facts(self.s.twin))
        self.assertEqual(other.decisions(), self.s.decisions())
        for x in (self.s.live, other.live):
            for _ in range(20):
                x.afternoon()
                x.morning()
        self.assertEqual(facts(other.live), facts(self.s.live))
        other.erp.db.close()

    def test_state_and_lookups_never_show_hidden_dates(self):
        for _ in range(5):
            self.s.next_day()
        text = json.dumps([self.s.state(), self.s.summary(), self.s.supplier_history(), [self.s.part_details(i) for i in PARTS]])
        other = self.s.live
        for i, x in enumerate(other.pos):
            x.arrives += 2 + i % 5
        self.assertEqual(text, json.dumps([self.s.state(), self.s.summary(), self.s.supplier_history(), [self.s.part_details(i) for i in PARTS]]))

    def test_restart_clears_the_history(self):
        self.s.next_day()
        self.s.restart()
        self.assertEqual(self.s.state()["history"], [])


def block(**k):
    return types.SimpleNamespace(**k)


class FakeClient:
    """Plays back scripted replies and records what it was sent."""
    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []
        self.beta = block(messages=block(create=self.create))

    def create(self, **k):
        self.sent.append({**k, "messages": list(k["messages"])})
        stop, content = self.replies.pop(0)
        return block(stop_reason=stop, content=content)


class AssistantTest(WithService):
    def ask(self, *replies, q="Why?"):
        self.client = FakeClient(*replies)
        return assistant.ask_claude(self.s, q, [], self.client)

    def use(self, name, **args):
        return block(type="tool_use", id="t1", name=name, input=args)

    def say(self, text):
        return ("end_turn", [block(type="text", text=text)])

    def test_looks_up_then_answers(self):
        cost = self.s.summary()["projected_late_cost_if_nothing_is_done"]
        r = self.ask(("tool_use", [self.use("morning_summary")]), self.say(f"About ${cost:,.0f} is at stake."))
        self.assertEqual(r["check"], [])
        self.assertEqual(r["looked_up"], ["morning_summary"])
        self.assertFalse(self.client.sent[1]["messages"][-1]["content"][0]["is_error"])

    def test_made_up_figures_are_flagged(self):
        r = self.ask(("tool_use", [self.use("supplier_history")]), self.say("You will save $98,765."))
        self.assertEqual(r["check"], ["98,765"])

    def test_figure_check_allows_rounding_but_not_wrong_cents(self):
        self.assertEqual(assistant.unsupported("$272, $271.50 and 6.8 days", ['{"a": 271.5, "b": 6.8}']), [])
        self.assertEqual(assistant.unsupported("$271.55", ['{"a": 271.5}']), ["271.55"])

    def test_bad_lookup_is_returned_as_an_error(self):
        self.ask(("tool_use", [self.use("order_details", order_id="WO-none")]), self.say("No such order."))
        self.assertTrue(self.client.sent[1]["messages"][-1]["content"][0]["is_error"])

    def test_suggestion_waits_for_approval(self):
        po = next(x for x in self.s.live.pos if x.kind == "normal")
        fee = self.s.live.rush_cost(po)
        self.ask(("tool_use", [self.use("test_fix", rush=[po.id], buy=[])]), ("tool_use", [self.use("propose_fix", rush=[po.id], buy=[], why="It helps.")]), self.say("Added."))
        self.assertEqual(self.s.live.total(), 0)
        idea = next(d for d in self.s.decisions() if d["source"] == "assistant")
        self.s.decide(idea["id"], True, idea["title"])
        self.assertAlmostEqual(self.s.live.total(), fee, places=2)

    def test_stops_on_refusal_cut_off_and_endless_lookups(self):
        self.assertIn("declined", self.ask(("refusal", []))["answer"])
        self.assertIn("cut off", self.ask(("max_tokens", [self.use("morning_summary")]))["answer"])
        self.assertIn("too many", self.ask(*[("tool_use", [self.use("supplier_history")])] * assistant.MAX_TURNS)["answer"])

    def test_request_is_accepted_by_the_real_library(self):
        """The official SDK builds and sends the request; only the network is replaced."""
        try:
            import anthropic
            import httpx2 as httpx
        except ImportError:
            self.skipTest("anthropic is not installed")
        sent = []

        def reply(request):
            sent.append((request.headers, json.loads(request.content)))
            return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": assistant.MODEL, "stop_reason": "end_turn", "stop_sequence": None,
                                             "content": [{"type": "text", "text": "All fine."}], "usage": {"input_tokens": 1, "output_tokens": 1}})
        client = anthropic.Anthropic(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(reply)))
        self.assertEqual(assistant.ask_claude(self.s, "Anything late?", [], client)["answer"], "All fine.")
        headers, body = sent[0]
        self.assertEqual(body["model"], assistant.MODEL)
        self.assertEqual(body["fallbacks"], "default")
        self.assertEqual(body["output_config"], {"effort": "medium"})
        self.assertIn("server-side-fallback", headers["anthropic-beta"])

    def test_every_tool_is_wired_up(self):
        sample = {"order_details": {"order_id": self.s.live.orders[0].id}, "part_details": {"part_id": "GM-075"},
                  "test_fix": {"rush": [], "buy": [{"part": next(i for i, x in PARTS.items() if x.spot), "qty": 2}]}}
        sample["propose_fix"] = {**sample["test_fix"], "why": "x"}
        for t in assistant.TOOLS:
            args = sample.get(t["name"], {})
            self.assertEqual(set(args), set(t["input_schema"]["required"]))
            json.dumps(assistant.call_tool(self.s, t["name"], args))


class GeminiTest(WithService):
    def ask(self, *replies, history=()):
        self.sent, replies = [], list(replies)

        def send(body):
            self.sent.append(json.loads(json.dumps(body)))
            return replies.pop(0)
        return assistant.ask_gemini(self.s, "Why?", list(history), send)

    def reply(self, *parts, reason="STOP"):
        return {"candidates": [{"finishReason": reason, "content": {"role": "model", "parts": list(parts)}}]}

    def test_looks_up_then_answers(self):
        call = {"functionCall": {"id": "c1", "name": "supplier_history", "args": {}}, "thoughtSignature": "abc"}
        r = self.ask(self.reply(call), self.reply({"text": "hidden", "thought": True}, {"text": "It costs"}, {"text": " $98,765."}), history=[{"q": "Hi", "a": "Hello"}])
        self.assertEqual((r["answer"], r["check"], r["looked_up"]), ("It costs $98,765.", ["98,765"], ["morning_summary", "supplier_history"]))
        turns = self.sent[1]["contents"]
        self.assertEqual([t["role"] for t in turns], ["user", "model", "user", "model", "user"])
        self.assertEqual(turns[3]["parts"][0], call)
        back = turns[4]["parts"][0]["functionResponse"]
        self.assertEqual((back["id"], back["name"]), ("c1", "supplier_history"))
        self.assertEqual(len(back["response"]["result"]), 6)
        self.assertIn("open_orders", self.sent[0]["systemInstruction"]["parts"][0]["text"])

    def test_suggestion_waits_for_approval_and_bad_calls_are_errors(self):
        po = next(x for x in self.s.live.pos if x.kind == "normal").id
        self.ask(self.reply({"functionCall": {"name": "propose_fix", "args": {"rush": [po], "buy": [], "why": "Helps."}}}, {"functionCall": {"name": "approve", "args": {}}}), self.reply({"text": "Added."}))
        parts = self.sent[1]["contents"][-1]["parts"]
        self.assertIn("result", parts[0]["functionResponse"]["response"])
        self.assertIn("error", parts[1]["functionResponse"]["response"])
        self.assertEqual(self.s.live.total(), 0)
        self.assertTrue(any(d["source"] == "assistant" for d in self.s.decisions()))

    def test_blocked_cut_off_and_empty(self):
        self.assertEqual(self.ask({"promptFeedback": {"blockReason": "SAFETY"}})["answer"], assistant.DECLINED)
        self.assertEqual(self.ask(self.reply(reason="MAX_TOKENS"))["answer"], assistant.TOO_LONG)
        self.assertIn("ask again", self.ask(self.reply(reason="MALFORMED_FUNCTION_CALL"))["answer"])

    def test_next_model_steps_in_when_one_is_busy(self):
        tried = []

        def send(model, body):
            tried.append(model)
            if len(tried) == 1:
                raise assistant.Busy("busy")
            return self.reply({"text": "Fine."})
        with mock.patch.object(assistant, "provider", return_value="Gemini"), mock.patch.object(assistant, "_gemini_send", send):
            r = assistant.ask(self.s, "Hi")
            self.assertEqual((r["answer"], r["model"], tried), ("Fine.", assistant.GEMINI_MODELS[1], list(assistant.GEMINI_MODELS[:2])))
            with mock.patch.object(assistant, "_gemini_send", side_effect=assistant.Busy("busy")), self.assertRaises(assistant.AssistantError):
                assistant.ask(self.s, "Hi")

    def test_same_idea_is_not_added_twice(self):
        po = next(x for x in self.s.live.pos if x.kind == "normal").id
        self.s.propose_fix("x", [po], [])
        with self.assertRaises(ValueError):
            self.s.propose_fix("x", [po], [])

    def test_key_file(self):
        env = pathlib.Path(self.dir.name) / ".env"
        with mock.patch.object(assistant, "ENV", env), mock.patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(assistant.provider())
            env.write_text("# note\nGEMINI_API_KEY=\nGEMINI_MODEL=\n", encoding="utf-8")
            self.assertIsNone(assistant.provider())
            env.write_text('GEMINI_API_KEY = "abc-123"\r\n', encoding="utf-8-sig")
            self.assertEqual((assistant.provider(), assistant.setting("GEMINI_API_KEY")), ("Gemini", "abc-123"))


class ServerTest(WithService):
    def setUp(self):
        super().setUp()
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.s))
        self.base = f"127.0.0.1:{self.http.server_port}"
        self.patch = mock.patch.object(server, "HOSTS", {self.base})
        self.patch.start()
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.patch.stop()
        super().tearDown()

    def call(self, path, body=None, **headers):
        data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(f"http://{self.base}{path}", data, {"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_pages_and_actions(self):
        for p in ("/", "/api/state", "/api/results", "/sample-orders.xlsx", "/sample-datacenter.xlsx"):
            self.assertEqual(self.call(p)[0], 200, p)
        self.assertEqual(self.call("/../plant.db")[0], 404)
        day = self.s.live.day
        self.assertEqual(self.call("/api/next-day", {})[0], 200)
        self.assertEqual(self.s.live.day, day + 1)
        self.assertEqual(self.call("/api/decide", {"id": "zz", "approve": True, "title": "x"})[0], 400)

    def test_other_websites_are_refused(self):
        day = self.s.live.day
        self.assertEqual(self.call("/api/next-day", {}, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.call("/api/next-day", {}, Host="evil.example")[0], 403)
        self.assertEqual(self.call("/api/next-day", {}, **{"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(self.s.live.day, day)

    def test_workbook_upload(self):
        code, body = self.call("/api/your-data", PATH.read_bytes(), **{"Content-Type": server.XLSX})
        r = json.loads(body)
        self.assertEqual((code, r["ok"], len(r["decisions"])), (200, True, 3))
        self.assertEqual(self.call("/api/your-data", PATH.read_bytes())[0], 403)
        self.assertEqual(self.call("/api/your-data", PATH.read_bytes(), **{"Content-Type": server.XLSX, "Origin": "http://evil.example"})[0], 403)
        self.assertFalse(json.loads(self.call("/api/your-data", b"hello", **{"Content-Type": server.XLSX})[1])["ok"])

    def test_chat_without_a_key_says_so(self):
        with mock.patch.object(assistant, "provider", return_value=None):
            code, body = self.call("/api/ask", {"question": "hi"})
        self.assertEqual(code, 502)
        self.assertIn(b"API key", body)


class YourDataTest(unittest.TestCase):
    """The Excel route must give the decisions the benchmark tested, and must not guess when a file is wrong."""

    @classmethod
    def setUpClass(cls):
        cls.book = {k: [list(c) for _, c in rows] for k, rows in excel.read(PATH.read_bytes())[0].items()}
        cls.base = yourdata.analyse(PATH.read_bytes())

    def plan(self, **cells):
        """Plan the sample file after changing cells, given as Sheet=[(row, heading, value)]."""
        book = {k: [list(r) for r in rows] for k, rows in self.book.items()}
        for sheet, edits in cells.items():
            rows = book[sheet.replace("_", " ")]
            for row, head, v in edits:
                at = rows[0].index(head)
                rows[row - 1] += [None] * (at + 1 - len(rows[row - 1]))
                rows[row - 1][at] = v
        return self.analyse(book)

    @staticmethod
    def analyse(book):
        return yourdata.analyse(excel.write([(k, [12] * 12, rows) for k, rows in book.items()]), dt.date(2026, 10, 5))

    def said(self, r, words):
        self.assertTrue(any(words in x["where"] + ": " + x["what"] for x in r["problems"] + r["notes"]), (words, r["problems"], r["notes"]))

    def test_same_decisions_as_the_tested_planner(self):
        """Simulated mornings go out to a workbook and back, on every weekday. Every decision and date must match."""
        mornings = decisions = 0
        for seed in range(400, 420):
            p, usual = Plant(seed), rush_policy(15)
            while p.day < 130:
                p.morning()
                if p.day >= 30 and p.day % 9 == seed % 9 and p.orders:
                    q, _, how = yourdata.load(workbook(p, DATE + dt.timedelta(mornings % 5)), DATE)
                    (a, _, (cost, after)), (b, _, (cost2, after2)) = plan(p), plan(q, how)
                    clean = lambda ds, day: [(d.kind, d.cost, round(d.avoids, 4), d.steps, [(h["order"], h["before"] - day, h["after"] - day, h["due"] - day) for h in d.helps]) for d in ds]
                    self.assertEqual(clean(a, p.day), clean(b, 0))
                    self.assertEqual({k: v[0] - p.day for k, v in after.items()}, {k: v[0] for k, v in after2.items()})
                    self.assertAlmostEqual(cost, cost2, 2)
                    mornings, decisions = mornings + 1, decisions + len(a)
                p.afternoon(usual(p))
        self.assertGreater(mornings, 200)      # the README says more than 200
        self.assertGreater(decisions, 50)

    def test_sample_file_and_page_are_up_to_date(self):
        def unpacked(data):                       # Windows and Linux mark the zip itself differently
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return {n: z.read(n) for n in z.namelist()}
        self.assertEqual(unpacked(PATH.read_bytes()), unpacked(workbook(morning())))
        page = (PATH.parent / "index.html").read_text(encoding="utf-8")
        data = json.JSONDecoder().raw_decode(page, page.index("window.DEMO=") + 12)[0]
        for name in demo.CODE:
            self.assertEqual(data["code"][name], (PATH.parent.parent / "ctb" / name).read_text(encoding="utf-8"), name)
        self.assertEqual(base64.b64decode(data["sample"]), PATH.read_bytes())
        self.assertEqual(unpacked(datacenter.PATH.read_bytes()), unpacked(datacenter.workbook()))
        self.assertEqual(base64.b64decode(data["datacenter"]), datacenter.PATH.read_bytes())

    def test_rewriting_changes_nothing(self):
        self.assertTrue(self.base["ok"])
        self.assertEqual(self.analyse(self.book), self.base)

    def test_sap_headings_and_a_title_row(self):
        names = {"Orders": {"Product": "Material", "Due date": "Basic fin. date", "Quantity": "Order quantity (GMEIN)"}, "Parts": {"Part": "Material", "On hand": "Unrestricted", "Supplier": "Vendor"},
                 "Purchase orders": {"Purchase order": "Purchasing Document", "Part": "Material", "Open quantity": "Still to be delivered (qty)", "Promised date": "Delivery date"}, "BOM": {"Product": "Material", "Part": "Component", "Quantity per unit": "Comp. Qty (CUn)"}}
        book = {k: [[names.get(k, {}).get(h, h) for h in rows[0]], *rows[1:]] for k, rows in self.book.items()}
        self.assertEqual(self.analyse(book), self.base)
        book["Orders"] = [["Open orders"], [None], *book["Orders"]]
        self.assertEqual(self.analyse(book), self.base)

    def test_unreadable_cells_stop_the_plan_and_name_the_row(self):
        mg1 = next(i for i, r in enumerate(self.book["BOM"], 1) if r[0] == "MG1")
        for cells, words in (({"Orders": [(3, "Quantity", "abc")]}, "Orders, row 3: “Quantity” should be a number"), ({"Orders": [(4, "Due date", "soon")]}, "Orders, row 4: “Due date” should be a date"),
                             ({"Parts": [(5, "On hand", "12,5")]}, "Parts, row 5"), ({"Orders": [(2, "Order", None)]}, "“Order” is blank"), ({"Orders": [(9, "Assembly hours left", 1e300)]}, "too large"),
                             ({"Orders": [(1, "Quantity", "Pieces")]}, "The column “Quantity” is missing"), ({"Orders": [(17, "Product", "ZZ")]}, "isn’t in the BOM sheet"), ({"BOM": [(mg1, "Part", "ZZ")]}, "isn’t in the Parts sheet")):
            r = self.plan(**cells)
            self.assertFalse(r["ok"], words)
            self.said(r, words)
        self.assertFalse(self.analyse({k: v for k, v in self.book.items() if k != "BOM"})["ok"])
        for junk in (b"", b"hello", PATH.read_bytes()[:3000], bytes.fromhex("d0cf11e0a1b11ae1") + b"0" * 99):
            self.assertFalse(yourdata.analyse(junk)["ok"])

    def test_assumptions_are_stated(self):
        self.said(self.plan(Parts=[(5, "On hand", None)]), "counted as 0")
        self.said(self.plan(Orders=[(3, "Late charge per day", None)]), "2% of the order’s value")
        self.said(self.plan(Purchase_orders=[(3, "Promised date", "09/30/2026"), (3, "Supplier confirmed date", None)]), "Ask the supplier")
        self.said(self.analyse({k: v for k, v in self.book.items() if k != "Suppliers"}), "no delivery history")
        self.said(self.plan(Orders=[(17, "Due date", dt.date(2027, 3, 1))]), "left out")

    def test_numbers_dates_and_codes(self):
        self.assertEqual([yourdata.number(x) for x in ("1,250.00", "$310", "5-", "(7)", "8%", "12,5", "abc", "1.250,00", "")], [1250, 310, -5, -7, 0.08, None, None, None, None])
        day = dt.date(2026, 10, 9)
        self.assertEqual({yourdata.date(x) for x in (46304, 46304.75, "2026-10-09", "10/9/2026", "09.10.2026", "Oct 9, 2026", "Fri, Oct 9, 2026", "2026-10-09 00:00:00", "20261009")}, {day})
        self.assertEqual(yourdata.date(46304 - 1462, True), day)
        self.assertEqual([yourdata.date(x) for x in ("soon", 12, True, "13/13/2026")], [None] * 4)
        self.assertEqual(yourdata.key("0001234"), yourdata.key(1234))
        sat = dt.date(2026, 10, 10)
        self.assertEqual((yourdata.workday(sat), yourdata.workday(sat, True)), (yourdata.workday(day), yourdata.workday(day) + 1))

    def test_part_of_a_metre(self):
        """0.1 m three times is exactly 0.3 m, so a full shelf is never called a shortage."""
        rows = lambda h, *r: [h.split("|"), *map(list, r)]
        r = self.analyse({"Orders": rows("Order|Product|Quantity|Due date|Assembly hours left|Order value", ("1", "A", 3, 46304, 4, 1000)), "Parts": rows("Part|On hand", ("belt", 0.3)), "BOM": rows("Product|Part|Quantity per unit", ("A", "belt", 0.1)),
                          "Purchase orders": rows("Purchase order|Part|Open quantity|Promised date"), "Settings": rows("Setting|Value", ("Assembly hours per working day", 8))})
        self.assertEqual((r["ok"], r["late_before"], r["uncovered"]), (True, 0, []), r["problems"])

    def test_quoted_rush_and_no_rush(self):
        rushed = next(s["ref"] for d in self.base["decisions"] for s in d["steps"] if s["ref"])
        row = next(i for i, r in enumerate(self.book["Purchase orders"], 1) if r[0] == rushed)
        refs = lambda r: [s["ref"] for d in r["decisions"] for s in d["steps"]]
        self.assertNotIn(rushed, refs(self.plan(Purchase_orders=[(row, "Can be rushed", "No")])))
        self.assertNotIn(rushed, refs(self.plan(Purchase_orders=[(row, "Rush fee quoted", 90000)])))
        cheap = self.plan(Purchase_orders=[(row, "Rush fee quoted", 10)])
        self.assertEqual(next(s["cost"] for d in cheap["decisions"] for s in d["steps"] if s["ref"] == rushed), 10)

    def test_downloaded_plan(self):
        r = self.plan(Orders=[(2, "Order", "=1+1"), (3, "Order", "<b>x</b>")])
        book, _ = excel.read(yourdata.report(r))
        self.assertEqual(list(book), ["Do today", "Orders", "Build order", "Check your data"])
        self.assertLessEqual({"=1+1", "<b>x</b>"}, {c[0] for _, c in book["Orders"]})
        with zipfile.ZipFile(io.BytesIO(yourdata.report(r))) as z:
            self.assertNotIn(b"<f>", b"".join(z.read(n) for n in z.namelist()))                 # no formulas, whatever was typed
        self.assertEqual(round(sum(c[7] for _, c in book["Do today"] if isinstance(c[0], int))), round(r["spend"]))
        self.assertEqual(len(book["Build order"]) - 1, len(r["sequence"]))


class DatacenterSampleTest(unittest.TestCase):
    def test_synthetic_long_lead_workbook_plans(self):
        data = datacenter.PATH.read_bytes()
        book, _ = excel.read(data)
        readme = " ".join(str(c) for _, row in book["Read me"] for c in row if c)
        self.assertIn("SYNTHETIC DATA", readme)
        orders = [r for _, r in book["Orders"][1:] if r and r[0]]
        self.assertGreaterEqual(len(orders), 20)
        self.assertLessEqual(len(orders), 30)
        names = " ".join(str(r[1]) for _, r in book["Parts"][1:] if r and r[1]).lower()
        for word in ("switchgear", "chiller", "generator", "ups", "busway"):
            self.assertIn(word, names)
        leads = [r[5] for _, r in book["Parts"][1:] if r and isinstance(r[5], (int, float))]
        self.assertGreaterEqual(min(leads), 50)
        self.assertGreaterEqual(max(leads), 120)
        plan = yourdata.analyse(data, datacenter.DATE)
        self.assertTrue(plan["ok"], plan.get("problems"))
        self.assertEqual(plan["open"], len(orders))
        self.assertGreater(plan["late_before"], 0)


class SqlKpiTest(unittest.TestCase):
    def test_queries_run_on_the_practice_erp_and_skip_hidden_dates(self):
        files = kpis.queries()
        self.assertGreaterEqual(len(files), 5)
        self.assertLessEqual(len(files), 6)
        for path in files:
            text = path.read_text(encoding="utf-8").lower()
            self.assertNotRegex(text, r"\bfrom\s+sim_delivery\b|\bjoin\s+sim_delivery\b", path.name)
        payload = kpis.collect()
        self.assertEqual(payload["shipped_orders"], payload["queries"]["01_otif.sql"]["result"][0]["shipped_orders"])
        self.assertGreater(payload["queries"]["01_otif.sql"]["result"][0]["shipped_orders"], 0)
        self.assertEqual(payload["queries"]["03_abc_xyz.sql"]["rows"], 11)
        self.assertGreater(payload["queries"]["04_open_po_aging.sql"]["rows"], 0)
        self.assertEqual(payload["queries"]["05_supplier_lateness.sql"]["rows"], 6)
        self.assertEqual(payload["queries"]["06_inventory_vs_open_demand.sql"]["rows"], 11)
        self.assertGreater(payload["queries"]["02_shortage_root_cause.sql"]["rows"], 0)


class QuickBenchmarkTest(unittest.TestCase):
    def test_quick_mode_writes_a_smoke_check_and_leaves_the_headline_file_alone(self):
        headline = ROOT / "results" / "results.json"
        before = headline.read_bytes()
        from concurrent.futures import ProcessPoolExecutor
        from ctb.benchmark import quick
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "quick.json"
            with ProcessPoolExecutor() as pool:
                data = quick(pool, out)
            out.write_text(json.dumps(data))
            data = json.loads(out.read_text())
        self.assertEqual(headline.read_bytes(), before)
        self.assertTrue(data["smoke_check"])
        self.assertFalse(data["headline"])
        self.assertEqual(data["plants"], 20)
        self.assertIn("Typical", data["scenarios"])
        self.assertEqual(QUICK_OUT.name, "results-quick.json")
        self.assertIn("saving", data["scenarios"]["Typical"]["vs_usual"])
        self.assertIn("low", data["scenarios"]["Typical"]["vs_usual"])


if __name__ == "__main__":
    unittest.main()
