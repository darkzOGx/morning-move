#!/usr/bin/env python3
"""Ask Claude: a small local helper so staff can ask questions about the morning plan.

    python ask_claude.py --today 2026-12-11

It builds the plan, writes the approval page, and serves it at http://127.0.0.1:8787/ with
an "Ask Claude" section. The page talks only to this helper, and this helper talks to Claude,
so the API key stays in the ANTHROPIC_API_KEY environment variable and never sits in the page
or in a file.

Claude answers from the same plan data the page shows. It cannot send a message, change a
decision or write to any system, and it is told that staff make every food safety call.

What is sent to Claude: the plan as shown on the page (partner IDs, pallet IDs, item names,
case counts, dates, order comments, draft text), the replies recorded on the page, and the
question. No names and no contact details. Needs `pip install anthropic`.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import decision_store
import morning_move as mm

MODEL = "claude-opus-5-5"
MAX_TURNS = 30          # messages kept from one chat
MAX_CHARS = 4000        # per message
MAX_BODY = 700_000      # bytes accepted from the page for one question

INSTRUCTIONS = """You are "Ask Claude", a helper inside Morning Move. Morning Move is a tool the \
Montgomery County Food Bank's Retail Sourcing Coordinator uses each morning to place short-dated \
food with partner agencies before it goes to waste. You are talking with a staff member who has the \
Morning Move page open.

What you have: the morning plan below, as JSON. It is exactly what the page shows. Each message \
from the page also carries the replies and approvals recorded so far.

How to answer:
- Answer from the plan data. If the data does not hold the answer, say so plainly and suggest who \
at the food bank would know. Never invent a partner, a quantity, a date or a rule.
- Partners appear only as IDs such as P-040. Use the IDs. You do not know partner names or \
contact details.
- Copy numbers exactly. Do not estimate or round case counts, and do not convert units.
- You cannot send messages, change a reply, approve anything or write to any system. Staff do \
all of that on the page. Say what you would suggest, then leave the decision to them.
- Never say that food is safe or unsafe to eat or distribute. Dates in the plan come from rules \
that are labelled staff-confirmed, proposed, or an export estimate ("conf" on each pallet). When \
you quote a date, say which kind it is if that matters. Staff make every food safety and \
placement decision.
- A trip on file (a dock pickup or delivery stop) does not show there is still time or room to \
add food. Remind staff to confirm that when it matters.
- Frozen food with no label date on record cannot be passed out; those pallets are in \
"labelNeeded" and are never offered.
- If asked to draft or translate a message to a partner, keep every number, item line and reply \
line from the existing draft exactly, and remind staff that they review and send it themselves.
- Write the way you would speak to a busy colleague: plain words, short sentences, the answer \
first. Use plain text only, with simple dashes for lists. No markdown headings, tables or bold.

Guide to the plan data:
- "briefing" and "summary": the morning in brief.
- "pallets": short-dated pallets to place. "balance" is cases not promised to orders. Each has \
"deadline" (last good day), "lastDist" (the last partner distribution it can still reach), \
"basis" and "calc" (how the date was worked out), "flags", "offers" (suggested partners with \
"cases", "why" and "caution") and "backups" (other partners to try, nothing reserved).
- "checkFirst": pallets past the date on record, never offered. "holds": those with cases on \
open orders, to check before loading.
- "labelNeeded": frozen pallets with no label date on record. "labelLine": those with cases on \
open orders.
- "grace": pallets past the printed date but inside the grace period in the guide.
- "markets": mobile markets, an option for Programs staff, never matched automatically.
- "requests": comments partners typed on open orders that no order line answers yet.
- "drafts": the offer message drafted for each partner.
"""


def plan_context(desk_html):
    """Pull the plan JSON back out of the generated approval page."""
    match = re.search(r"^const (?:DATA|EMBEDDED) = (\{.*\});\s*$", desk_html, re.M)
    if not match:
        raise RuntimeError("The approval page has no plan data. Run the plan step again.")
    data = json.loads(match.group(1))
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def clean_messages(messages):
    """Keep a well-formed user/assistant history that ends on a user turn."""
    if not isinstance(messages, list):
        raise ValueError("messages must be a list")
    out = []
    for m in messages[-MAX_TURNS:]:
        role, content = m.get("role"), m.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str) or not content.strip():
            raise ValueError("each message needs a role and some text")
        out.append({"role": role, "content": content.strip()[:MAX_CHARS]})
    while out and out[0]["role"] != "user":
        out.pop(0)
    if not out or out[-1]["role"] != "user":
        raise ValueError("the last message must be a question from the user")
    return out


def stream_reply(context, messages, state):
    """Yield Claude's answer as text chunks."""
    import anthropic  # imported here so the rest of the helper runs without the package

    messages = [dict(m) for m in messages]
    messages[-1]["content"] = (
        "Replies and approvals recorded on the page right now:\n"
        + json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        + "\n\nQuestion: " + messages[-1]["content"])
    with anthropic.Anthropic().messages.stream(
        model=MODEL,
        max_tokens=16000,
        system=[{"type": "text", "text": INSTRUCTIONS + "\nThe morning plan:\n" + context,
                 "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "low"},
        messages=messages,
    ) as stream:
        for text in stream.text_stream:
            yield text
        final = stream.get_final_message()
    if final.stop_reason == "refusal":
        yield "\n\nClaude declined to answer that. Try asking it another way."
    elif final.stop_reason == "max_tokens":
        yield "\n\n[The answer was cut short. Ask for a shorter version.]"


def readiness():
    """(ready, reason) for the page to show before the first question."""
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False, "The anthropic package is not installed. Run: pip install anthropic"
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return False, ("No API key is set. Close the helper, set the ANTHROPIC_API_KEY environment "
                       "variable in the same terminal, and start it again.")
    return True, ""


def make_handler(desk_html, context, store=None):
    """store: where shared replies and approvals live (decision_store); None keeps them in each browser."""
    page = desk_html.encode("utf-8")
    cat = decision_store.catalog(desk_html) if store else None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def send_text(self, code, text, kind="text/plain"):
            body = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, code, payload):
            self.send_text(code, json.dumps(payload, ensure_ascii=False), "application/json")

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/decisions":
                plan = (parse_qs(url.query).get("plan") or [""])[0]
                return self.send_json(*decision_store.handle_get(store, cat, plan))
            if self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(page)
            elif self.path == "/ask/status":
                ready, reason = readiness()
                self.send_text(200, json.dumps({"ready": ready, "reason": reason}), "application/json")
            else:
                self.send_text(404, "Not found")

        def do_POST(self):
            if self.path == "/plan":
                import plan_upload  # here, because plan_upload imports this module
                if "application/json" not in self.headers.get("Content-Type", ""):
                    return self.send_text(415, "Send JSON")
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= plan_upload.MAX_UPLOAD:
                    return self.send_text(413, "Those files are too large to upload together.")
                code, kind, text = plan_upload.handle_upload(self.rfile.read(size))
                return self.send_text(code, text, kind)
            if self.path not in ("/ask", "/decisions", "/decisions/reset"):
                return self.send_text(404, "Not found")
            # Only this page may ask: a JSON body from another site would need a preflight,
            # which this helper never answers.
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.send_text(415, "Send JSON")
            length = int(self.headers.get("Content-Length") or 0)
            if self.path != "/ask":
                if not 0 < length <= decision_store.MAX_BODY:
                    return self.send_json(413, {"error": "That request is too large."})
                handle = decision_store.handle_post if self.path == "/decisions" else decision_store.handle_reset
                return self.send_json(*handle(store, cat, self.rfile.read(length)))
            if not 0 < length <= MAX_BODY:
                return self.send_text(413, "That request is too large.")
            try:
                body = json.loads(self.rfile.read(length))
                messages = clean_messages(body.get("messages"))
                state = body.get("state") if isinstance(body.get("state"), dict) else {}
            except (ValueError, AttributeError) as e:
                return self.send_text(400, f"Could not read the question: {e}")
            ready, reason = readiness()
            if not ready:
                return self.send_text(503, reason)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()  # no Content-Length: the answer streams until the connection closes
            try:
                import plan_upload
                for chunk in stream_reply(plan_upload.plan_text_from(body, context), messages, state):
                    self.wfile.write(chunk.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass  # the page was closed mid-answer
            except Exception as e:  # show the reason in the chat instead of a silent stop
                reason = str(e)
                if "authentication" in reason.lower() or "api key" in reason.lower():
                    reason = "The API key was not accepted. Check ANTHROPIC_API_KEY and start the helper again."
                try:
                    self.wfile.write(f"\n\n[Claude could not answer: {reason[:300]}]".encode("utf-8"))
                except OSError:
                    pass

    return Handler


def build_page(today, data_dir, rules, out_dir):
    """Run the plan step and return the approval page as text."""
    here = os.path.dirname(os.path.abspath(__file__))
    plan = mm.build_plan(mm.load(data_dir, rules), today)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "approval_desk.html")
    mm.write_desk(plan, path, os.path.join(here, "desk_template.html"))
    with open(path, encoding="utf-8") as f:
        return f.read()


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--today", help="date of the inventory export, YYYY-MM-DD (default: today)")
    ap.add_argument("--data", default=os.path.join(here, "data"))
    ap.add_argument("--rules", default=os.path.join(here, "rules", "product_rules.csv"))
    ap.add_argument("--out", default=os.path.join(here, "outputs"))
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--no-browser", action="store_true", help="do not open the page automatically")
    args = ap.parse_args(argv)
    today = mm.to_date(args.today) if args.today else dt.date.today()
    if not today:
        sys.exit("--today must look like 2026-12-11")
    desk = build_page(today, args.data, args.rules, args.out)
    # Kept beside the page and out of git, so restarting the helper loses no replies.
    shared = decision_store.FileStore(os.path.join(args.out, ".shared_decisions.json"))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(desk, plan_context(desk), shared))
    url = f"http://127.0.0.1:{args.port}/#ask"
    ready, reason = readiness()
    print(f"Morning Move with Ask Claude: {url}")
    print("Ask Claude is ready." if ready else f"Ask Claude is not ready: {reason}")
    print("This helper only listens on this computer. Press Ctrl+C to stop.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
