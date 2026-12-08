import json
import pathlib
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from ctb import assistant, server
from ctb.agent import agent_policy, execute, plan, rush_policy, wait_policy
from ctb.benchmark import compare
from ctb.plant import PARTS, Plant
from ctb.service import CASES, Service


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

    def test_timed_cases(self):
        for i in range(len(CASES)):
            c = self.s.case(i)
            self.assertTrue(c["orders"])
            r = self.s.submit(i, 30, [], [], [])
            self.assertEqual(r["you"], r["nothing"])
        with self.assertRaises(ValueError):
            self.s.submit(0, 30, ["PO-none"], [], [])
        self.assertEqual(len(self.s.timed_results()), len(CASES))

    def test_restart_keeps_timed_results(self):
        self.s.submit(0, 30, [], [], [])
        self.s.next_day()
        self.s.restart()
        self.assertEqual(self.s.state()["history"], [])
        self.assertEqual(len(self.s.timed_results()), 1)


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
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://{self.base}{path}", data, {"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_pages_and_actions(self):
        for p in ("/", "/api/state", "/api/results", "/api/timed", "/api/case/0"):
            self.assertEqual(self.call(p)[0], 200, p)
        self.assertEqual(self.call("/api/case/99")[0], 404)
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

    def test_chat_without_a_key_says_so(self):
        with mock.patch.object(assistant, "provider", return_value=None):
            code, body = self.call("/api/ask", {"question": "hi"})
        self.assertEqual(code, 502)
        self.assertIn(b"API key", body)


if __name__ == "__main__":
    unittest.main()
