"""The grounded AI copilot: answers questions about the plan and can suggest fixes. Works with a Gemini or a Claude key.

Math decides, the copilot explains, a person approves. The model chooses which look-ups to make. The figures come
from the planning code, never from the model, and the assistant has no tool that spends money or changes an order:
its ideas join the approval list like any other.
"""
from __future__ import annotations

import functools
import importlib.util
import json
import os
import pathlib
import re
import urllib.error
import urllib.request

from .plant import PARTS

MODEL = "claude-opus-5-5"
GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite")     # the next one steps in if one is busy
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
ENV = pathlib.Path(__file__).resolve().parent.parent / ".env"
MAX_TURNS = 8
HISTORY = 6      # earlier questions and answers kept for follow-ups

SYSTEM = """You help a production planner at a conveyor manufacturer decide what to do about part shortages.

Look things up with the tools before answering, and use only figures and reasons the tools return. Never work out or guess a reason yourself. Dates read like "Wed wk 13": working days, Monday to Friday.
If asked "what if", use test_fix and report the fee, the late cost it avoids, and the reason it returns. Use propose_fix only when the planner asks you to suggest or add a fix, and only after test_fix shows it is worth it. You cannot approve, buy or rush anything, so never say that you have.
If the tools do not cover a question, say so plainly.
Answer in plain words, in under 120 words unless asked for more, with the conclusion first. Do not use tables or headings."""

_IDS = {"type": "array", "items": {"type": "string"}, "description": "Purchase order ids to rush, such as PO-1042. Empty if none."}
_BUY = {"type": "array", "description": "Parts to buy from a distributor. Empty if none.",
        "items": {"type": "object", "properties": {"part": {"type": "string"}, "qty": {"type": "integer"}}, "required": ["part", "qty"], "additionalProperties": False}}


def _tool(name, description, props):
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}}


TOOLS = [
    _tool("morning_summary", "Today's late orders, the projected late cost, and the decisions the planning code recommends. Start here for general questions.", {}),
    _tool("order_details", "One open order: due date, late charge, projected finish, and each part it needs.", {"order_id": {"type": "string"}}),
    _tool("part_details", "One part: stock, open purchase orders with expected dates and rush fees, and the orders waiting for it.", {"part_id": {"type": "string", "description": "One of: " + "; ".join(f"{p.id} = {p.name}" for p in PARTS.values())}}),
    _tool("supplier_history", "How often each supplier has been late so far, and by how much.", {}),
    _tool("test_fix", "Price an idea and project its effect on late orders, without doing it.", {"rush": _IDS, "buy": _BUY}),
    _tool("propose_fix", "Add an idea to the planner's approval list. It does nothing until a person approves it.", {"rush": _IDS, "buy": _BUY, "why": {"type": "string", "description": "One or two plain sentences."}}),
]


class AssistantError(Exception):
    """A problem the person can read and act on."""


class Busy(AssistantError):
    """This model cannot take the question now, but another one might."""


def setting(name):
    """From the computer's environment, or from the .env file, read afresh so a new key works straight away."""
    if os.environ.get(name):
        return os.environ[name]
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8-sig").splitlines():
            m = re.match(rf"""\s*{name}\s*=\s*["']?([^"'\s#]+)""", line)
            if m:
                return m.group(1)
    return None


def provider():
    """Which AI the chat will use, or None without a key. Gemini wins if both keys are there."""
    if setting("GEMINI_API_KEY"):
        return "Gemini"
    if setting("ANTHROPIC_API_KEY") and importlib.util.find_spec("anthropic"):
        return "Claude"
    return None


def call_tool(service, name, args):
    out = {"morning_summary": service.summary, "order_details": service.order_details, "part_details": service.part_details,
           "supplier_history": service.supplier_history, "test_fix": service.test_fix, "propose_fix": service.propose_fix}[name](**args)
    if name == "test_fix":
        from .agent import label
        out = {k: v for k, v in out.items() if k != "_steps"}
        out["orders_changed"] = [{**h, "before": label(h["before"]), "after": label(h["after"]), "due": label(h["due"])} for h in out["orders_changed"]]
    return out


def _numbers(text):
    return [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.-])\$?(\d[\d,]*(?:\.\d+)?)(?![\w-])", text)]


def unsupported(answer, sources):
    """Figures in the answer that appear in nothing the assistant looked up (or was asked), allowing for rounding."""
    known = {n for s in sources for n in _numbers(s)}
    bad = []
    for n in _numbers(answer):
        if n <= 12 and n == int(n):      # small counts ("two orders", "3 days") are checked by reading, not here
            continue
        near = (lambda k: max(0.5, 0.005 * k)) if n == int(n) else (lambda k: 0.051 if round(n, 1) == n else 0.0051)      # cents must be right, whole numbers may be rounded
        if not any(abs(n - k) <= near(k) for k in known) and n not in bad:
            bad.append(n)
    return [f"{n:,.0f}" if n == int(n) else f"{n:,.2f}" for n in bad]


def _look_up(service, name, args, looked, sources):
    """Run one look-up. Returns (text, failed)."""
    looked.append(name + ("(" + ", ".join(str(v) for v in args.values() if isinstance(v, str))[:40] + ")" if name.endswith("_details") else ""))
    try:
        body, bad = json.dumps(call_tool(service, name, args)), False
    except (ValueError, KeyError, TypeError) as e:
        body, bad = str(e), True
    sources.append(body)
    return body, bad


def _done(text, looked, sources=None):
    return {"answer": text or "No answer came back. Please ask again.", "looked_up": looked, "check": unsupported(text, sources) if sources else []}


TOO_LONG = "The answer was cut off. Try a narrower question."
TOO_MANY = "That took too many look-ups to answer. Try a narrower question."
DECLINED = "The assistant declined to answer that."


def ask(service, question, history=()):
    """One question. Returns {answer, looked_up, check}, or raises AssistantError."""
    who, history = provider(), list(history)[-HISTORY:]
    if who == "Gemini":
        for model in GEMINI_MODELS:
            try:
                return {**ask_gemini(service, question, history, functools.partial(_gemini_send, model)), "model": model}
            except Busy as e:
                problem = e
        raise problem
    if who is None:
        raise AssistantError("The chat needs a Gemini or Claude API key. See the README.")
    import anthropic
    try:
        return ask_claude(service, question, history, anthropic.Anthropic(api_key=setting("ANTHROPIC_API_KEY")))
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise AssistantError("Claude did not accept the API key. Check it in the .env file.") from None
    except anthropic.RateLimitError:
        raise AssistantError("Claude's usage limit was reached. Wait a minute and ask again.") from None
    except anthropic.APIStatusError as e:
        raise AssistantError(f"Claude could not answer ({e.status_code}). {e.message}") from None
    except anthropic.APIConnectionError:
        raise AssistantError("Could not reach Claude. Check your internet connection.") from None


# ---------------------------------------------------------------- Claude
def ask_claude(service, question, history, client):
    messages = [m for h in history for m in ({"role": "user", "content": h["q"]}, {"role": "assistant", "content": h["a"]})]
    messages.append({"role": "user", "content": question})
    looked, sources = [], [question, *(h["a"] for h in history)]
    for _ in range(MAX_TURNS):
        r = client.beta.messages.create(model=MODEL, max_tokens=16000, system=SYSTEM, tools=TOOLS, messages=messages,
                                        output_config={"effort": "medium"}, cache_control={"type": "ephemeral"},
                                        betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        if r.stop_reason == "refusal":
            return _done(DECLINED, looked)
        if r.stop_reason == "max_tokens":
            return _done(TOO_LONG, looked)
        calls = [b for b in r.content if b.type == "tool_use"]
        if not calls:
            return _done("\n".join(b.text for b in r.content if b.type == "text").strip(), looked, sources)
        messages.append({"role": "assistant", "content": r.content})
        results = []
        for b in calls:
            body, bad = _look_up(service, b.name, b.input, looked, sources)
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": body, "is_error": bad})
        messages.append({"role": "user", "content": results})
    return _done(TOO_MANY, looked)


# ---------------------------------------------------------------- Gemini
def _gemini_tool(t):
    out = {"name": t["name"], "description": t["description"]}
    return {**out, "parametersJsonSchema": t["input_schema"]} if t["input_schema"]["properties"] else out


def _gemini_send(model, body):
    """Send one request to Google. The key travels in a header, never in the address."""
    req = urllib.request.Request(GEMINI_URL.format(model), json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "x-goog-api-key": setting("GEMINI_API_KEY") or ""})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        with e:
            raw = e.read().decode("utf-8", "replace")
        try:
            why = json.loads(raw)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            why = ""
        if e.code in (401, 403) or "API key" in why:
            raise AssistantError("Gemini did not accept the API key. Check it in the .env file.") from None
        if e.code == 429:
            raise Busy("Gemini's usage limit was reached. Wait a minute and ask again. If it keeps happening, today's free limit may be used up.") from None
        if e.code == 503:
            raise Busy("Gemini is busy right now. Try again in a minute.") from None
        raise AssistantError(f"Gemini could not answer ({e.code}). {why[:300]}") from None
    except TimeoutError:
        raise Busy("Gemini is taking too long. Try again in a minute.") from None
    except (urllib.error.URLError, ConnectionError):
        raise AssistantError("Could not reach Gemini. Check your internet connection.") from None


def ask_gemini(service, question, history, send):
    contents = [m for h in history for m in ({"role": "user", "parts": [{"text": h["q"]}]}, {"role": "model", "parts": [{"text": h["a"]}]})]
    contents.append({"role": "user", "parts": [{"text": question}]})
    now = json.dumps(service.summary())      # given up front: fewer requests, so quicker and kinder to the free limit
    system = SYSTEM + "\n\nThe morning summary has already been looked up for this question:\n" + now
    tools = [_gemini_tool(t) for t in TOOLS if t["name"] != "morning_summary"]
    looked, sources = ["morning_summary"], [question, now, *(h["a"] for h in history)]
    for _ in range(MAX_TURNS):
        r = send({"systemInstruction": {"parts": [{"text": system}]}, "contents": contents, "tools": [{"functionDeclarations": tools}],
                  "generationConfig": {"maxOutputTokens": 16000, "thinkingConfig": {"thinkingLevel": "low"}}})
        if not r.get("candidates"):
            return _done(DECLINED, looked)
        c = r["candidates"][0]
        reason, parts = c.get("finishReason", "STOP"), c.get("content", {}).get("parts", [])
        if reason == "MAX_TOKENS":
            return _done(TOO_LONG, looked)
        if reason in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"):
            return _done(DECLINED, looked)
        if reason != "STOP":
            return _done("", looked)
        calls = [x["functionCall"] for x in parts if "functionCall" in x]
        if not calls:
            return _done("".join(x["text"] for x in parts if x.get("text") and not x.get("thought")).strip(), looked, sources)
        contents.append(c["content"])        # sent back exactly as received, signatures included
        results = []
        for f in calls:
            body, bad = _look_up(service, f["name"], f.get("args") or {}, looked, sources)
            results.append({"functionResponse": {**({"id": f["id"]} if f.get("id") else {}), "name": f["name"], "response": {"error": body} if bad else {"result": json.loads(body)}}})
        contents.append({"role": "user", "parts": results})
    return _done(TOO_MANY, looked)
