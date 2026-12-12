"""Hosted Morning Move for Vercel: a sign-in page, the approval page, and Ask Claude.

Everything is served by this one function, so nothing is reachable without signing in:

    /             the approval page (outputs/approval_desk.html), signed-in users only
    /login        the sign-in form (GET) and the sign-in check (POST)
    /logout       signs out
    /ask          Ask Claude, signed-in users only
    /ask/status   whether Ask Claude is ready, signed-in users only
    /plan         builds a plan from uploaded exports, signed-in users only; nothing is kept
    /decisions    shared replies and approvals (GET to read, POST to change one), signed-in only
    /decisions/reset   clears this morning's shared replies and approvals, signed-in only

Settings come from environment variables, never from this file, because the repository is public:

    MM_USER, MM_PASSWORD   the one sign-in everybody shares
    MM_SECRET              a long random string used to sign the session cookie
    ANTHROPIC_API_KEY      only needed for Ask Claude
    UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN
                           the shared store for replies and approvals (KV_REST_API_URL and
                           KV_REST_API_TOKEN also work). Without them each browser keeps its own.

If any of the first three is missing, nobody can sign in.

Run it on your own computer with:  python api/app.py   (then open http://127.0.0.1:8790/)
"""
import hashlib
import hmac
import html
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ask_claude  # noqa: E402  (needs ROOT on the path first)
import decision_store  # noqa: E402
import plan_upload  # noqa: E402

COOKIE = "mm_session"
SESSION_SECONDS = 12 * 60 * 60
MAX_FORM = 4_000
ROUTES = {"/": "page", "/index.html": "page", "/login": "login", "/logout": "logout",
          "/ask": "ask", "/ask/status": "status", "/plan": "plan",
          "/decisions": "decisions", "/decisions/reset": "decisions_reset"}

_page = {}


def desk():
    """The approval page and the plan data Claude answers from, read once per instance."""
    if not _page:
        with open(os.path.join(ROOT, "outputs", "approval_desk.html"), encoding="utf-8") as f:
            _page["html"] = f.read()
        _page["context"] = ask_claude.plan_context(_page["html"])
        _page["catalog"] = decision_store.catalog(_page["html"])
    return _page


_test_store = []  # tests put a MemoryStore here


def store():
    return _test_store[0] if _test_store else decision_store.from_env()


def settings():
    return (os.environ.get("MM_USER", ""), os.environ.get("MM_PASSWORD", ""),
            os.environ.get("MM_SECRET", ""))


def sign(expires, secret):
    return hmac.new(secret.encode(), str(expires).encode(), hashlib.sha256).hexdigest()


def new_session(now=None):
    """Cookie value for a fresh session, or '' when sign-in is not configured."""
    secret = settings()[2]
    if not secret:
        return ""
    expires = int(now if now is not None else time.time()) + SESSION_SECONDS
    return f"{expires}.{sign(expires, secret)}"


def session_ok(cookie_header, now=None):
    secret = settings()[2]
    if not secret:
        return False
    for part in (cookie_header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name != COOKIE:
            continue
        expires, _, mac = value.partition(".")
        if not expires.isdigit() or int(expires) < (now if now is not None else time.time()):
            return False
        return hmac.compare_digest(mac, sign(int(expires), secret))
    return False


def login_ok(username, password):
    user, secret_word, secret = settings()
    if not (user and secret_word and secret):
        return False  # not configured: fail closed
    # The username is accepted in any capitalisation ("mcfb" or "MCFB"). The password must match exactly.
    same_user = hmac.compare_digest(username.strip().casefold().encode(), user.strip().casefold().encode())
    same_word = hmac.compare_digest(password.encode(), secret_word.encode())
    return same_user and same_word


def login_page(failed=False, signed_out=False):
    note = ""
    if failed:
        note = "<p class='msg bad' role='alert'>That username or password is not right.</p>"
    elif signed_out:
        note = "<p class='msg'>You are signed out.</p>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>Morning Move · Sign in</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;background:#edf4e8;
font:16px/1.45 "Segoe UI",system-ui,Arial,sans-serif;color:#16211c}}
main{{background:#fff;border:1px solid #d5ddd8;border-radius:16px;padding:28px;width:100%;max-width:380px;
box-shadow:0 6px 22px #0a301b1a}}
h1{{font-size:1.5rem;margin:0 0 4px;color:#133f30;letter-spacing:-.02em}}
p{{margin:0 0 18px;color:#56655e;font-size:.9375rem}}
label{{display:block;font-weight:600;font-size:.875rem;margin:14px 0 6px}}
input{{width:100%;min-height:46px;padding:10px 12px;border:1px solid #a7b9aa;border-radius:9px;font:inherit}}
input:focus-visible,button:focus-visible{{outline:3px solid #b36220;outline-offset:2px}}
button{{width:100%;min-height:46px;margin-top:22px;border:0;border-radius:9px;background:#17573d;color:#fff;
font:inherit;font-weight:650;cursor:pointer}}
button:hover{{background:#0d4f37}}
.msg{{margin:0 0 4px;padding:9px 12px;border-radius:9px;background:#eef1ed;color:#16211c;font-size:.875rem}}
.msg.bad{{background:#fde8e8;color:#8f2a20}}
small{{display:block;margin-top:18px;color:#56655e;font-size:.8125rem}}
</style>
</head>
<body>
<main>
  <h1>Morning Move</h1>
  <p>Sign in to see the morning plan.</p>
  {note}
  <form method="post" action="/login">
    <label for="username">Username</label>
    <input id="username" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus>
    <label for="password">Password</label>
    <input id="password" name="password" type="password" autocomplete="current-password" required>
    <button type="submit">Sign in</button>
  </form>
  <small>Sample data only. Built at the Houston Claude Code Impact Lab for the Montgomery County Food Bank.</small>
</main>
</body>
</html>"""


class handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    # ---- helpers
    def route(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        return (query.get("route") or [ROUTES.get(url.path.rstrip("/") or "/", "")])[0], query

    def send_body(self, code, text, kind="text/plain", headers=()):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Robots-Tag", "noindex")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, where, headers=()):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()

    def cookie(self, value, age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
        return ("Set-Cookie", f"{COOKIE}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Lax{secure}")

    def signed_in(self):
        return session_ok(self.headers.get("Cookie", ""))

    # ---- routes
    def do_GET(self):
        route, query = self.route()
        if route == "login":
            if self.signed_in():
                return self.redirect("/")
            return self.send_body(200, login_page("error" in query, "out" in query), "text/html")
        if route == "logout":
            return self.redirect("/login?out=1", [self.cookie("", 0)])
        if route == "page":
            if not self.signed_in():
                return self.redirect("/login")
            return self.send_body(200, desk()["html"], "text/html")
        if route == "status":
            if not self.signed_in():
                return self.send_body(401, "Sign in first.")
            ready, reason = ask_claude.readiness()
            if not ready:
                reason = "Ask Claude is not set up on this site yet. The rest of the page works without it."
            return self.send_body(200, json.dumps({"ready": ready, "reason": reason}), "application/json")
        if route == "decisions":
            if not self.signed_in():
                return self.send_json(401, {"error": "Your session has ended. Sign in again."})
            try:
                return self.send_json(*decision_store.handle_get(store(), desk()["catalog"],
                                                                 (query.get("plan") or [""])[0]))
            except (OSError, RuntimeError, ValueError, TypeError):
                return self.send_json(503, {"error": "The shared store did not answer. Try again."})
        return self.send_body(404, "Not found")

    def send_json(self, code, payload):
        return self.send_body(code, json.dumps(payload, ensure_ascii=False), "application/json")

    def decisions_post(self, route, length):
        if not self.signed_in():
            return self.send_json(401, {"error": "Your session has ended. Sign in again."})
        if "application/json" not in self.headers.get("Content-Type", ""):
            return self.send_json(415, {"error": "Send JSON"})
        if not 0 < length <= decision_store.MAX_BODY:
            return self.send_json(413, {"error": "That request is too large."})
        handle = decision_store.handle_post if route == "decisions" else decision_store.handle_reset
        try:
            return self.send_json(*handle(store(), desk()["catalog"], self.rfile.read(length)))
        except (OSError, RuntimeError, ValueError, TypeError):
            return self.send_json(503, {"error": "The shared store did not answer. Try again."})

    def do_POST(self):
        route, _ = self.route()
        length = int(self.headers.get("Content-Length") or 0)
        if route == "login":
            if not 0 < length <= MAX_FORM:
                return self.redirect("/login?error=1")
            form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            if login_ok((form.get("username") or [""])[0], (form.get("password") or [""])[0]):
                return self.redirect("/", [self.cookie(new_session(), SESSION_SECONDS)])
            time.sleep(0.6)  # slow down guessing
            return self.redirect("/login?error=1")
        if route in ("decisions", "decisions_reset"):
            return self.decisions_post(route, length)
        if route not in ("ask", "plan"):
            return self.send_body(404, "Not found")
        if not self.signed_in():
            # Take what was sent before answering, so a large upload gets the 401 and not a dropped connection.
            self.rfile.read(max(0, min(length, plan_upload.MAX_UPLOAD)))
            return self.send_body(401, "Your session has ended. Reload the page and sign in again.")
        if route == "plan":
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.send_body(415, "Send JSON")
            if not 0 < length <= plan_upload.MAX_UPLOAD:
                return self.send_body(413, "Those files are too large to upload together.")
            code, kind, text = plan_upload.handle_upload(self.rfile.read(length))
            return self.send_body(code, text, kind)
        if "application/json" not in self.headers.get("Content-Type", ""):
            return self.send_body(415, "Send JSON")
        if not 0 < length <= ask_claude.MAX_BODY:
            return self.send_body(413, "That request is too large.")
        try:
            body = json.loads(self.rfile.read(length))
            messages = ask_claude.clean_messages(body.get("messages"))
            state = body.get("state") if isinstance(body.get("state"), dict) else {}
        except (ValueError, AttributeError) as e:
            return self.send_body(400, f"Could not read the question: {html.escape(str(e))}")
        ready, _ = ask_claude.readiness()
        if not ready:
            return self.send_body(503, "Ask Claude is not set up on this site yet.")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            context = plan_upload.plan_text_from(body, desk()["context"])
            for chunk in ask_claude.stream_reply(context, messages, state):
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # show the reason in the chat instead of a silent stop
            reason = str(e)
            if "authentication" in reason.lower() or "api key" in reason.lower():
                reason = "The API key was not accepted."
            try:
                self.wfile.write(f"\n\n[Claude could not answer: {reason[:300]}]".encode("utf-8"))
            except OSError:
                pass


if __name__ == "__main__":
    if not all(settings()):
        sys.exit("Set MM_USER, MM_PASSWORD and MM_SECRET in this terminal first.")
    print("Morning Move with sign-in at http://127.0.0.1:8790/  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", 8790), handler).serve_forever()
