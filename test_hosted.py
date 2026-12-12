"""Checks for the hosted sign-in (api/app.py). Run:  python -m unittest test_hosted -v

They start the hosted handler on this computer with made-up sign-in details.
"""
import http.client
import json
import os
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "api"))

TEST_ENV = {"MM_USER": "tester", "MM_PASSWORD": "local-test-only", "MM_SECRET": "not-a-real-secret-0123456789"}


class HostedServer(unittest.TestCase):
    """Starts the hosted handler; the test classes below share it."""

    @classmethod
    def setUpClass(cls):
        cls.saved = {k: os.environ.get(k) for k in list(TEST_ENV) + ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"]}
        os.environ.update(TEST_ENV)
        os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
        import app
        cls.app = app
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        for key, value in cls.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def call(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=headers or {})
        res = conn.getresponse()
        text = res.read().decode("utf-8", "replace")
        conn.close()
        return res, text

    def sign_in(self, username, password):
        return self.call("POST", "/login", urlencode({"username": username, "password": password}),
                         {"Content-Type": "application/x-www-form-urlencoded"})

    def session(self):
        res, _ = self.sign_in(TEST_ENV["MM_USER"], TEST_ENV["MM_PASSWORD"])
        return res.getheader("Set-Cookie").split(";")[0]


class HostedSignIn(HostedServer):
    def test_nothing_is_served_without_signing_in(self):
        res, _ = self.call("GET", "/")
        self.assertEqual((res.status, res.getheader("Location")), (303, "/login"))
        self.assertEqual(self.call("GET", "/ask/status")[0].status, 401)
        res, _ = self.call("POST", "/ask", '{"messages":[{"role":"user","content":"hi"}]}',
                           {"Content-Type": "application/json"})
        self.assertEqual(res.status, 401)
        for path in ("/outputs/approval_desk.html", "/data/shared_partners.csv", "/api/app.py"):
            self.assertEqual(self.call("GET", path)[0].status, 404, path)

    def test_the_sign_in_page_is_shown_and_holds_no_plan_data(self):
        res, text = self.call("GET", "/login")
        self.assertEqual(res.status, 200)
        self.assertIn('name="password"', text)
        for leak in ("PID4", "P-040", TEST_ENV["MM_PASSWORD"], TEST_ENV["MM_USER"]):
            self.assertNotIn(leak, text)

    def test_wrong_details_are_refused(self):
        for username, password in ((TEST_ENV["MM_USER"], "wrong"), ("wrong", TEST_ENV["MM_PASSWORD"]),
                                   ("", ""), (TEST_ENV["MM_USER"], TEST_ENV["MM_PASSWORD"] + " ")):
            res, _ = self.sign_in(username, password)
            self.assertEqual((res.status, res.getheader("Location")), (303, "/login?error=1"))
            self.assertIsNone(res.getheader("Set-Cookie"))

    def test_the_username_is_accepted_in_any_capitalisation_but_the_password_is_not(self):
        user, word = TEST_ENV["MM_USER"], TEST_ENV["MM_PASSWORD"]
        for typed in (user.upper(), user.lower(), user.title(), f"  {user.upper()} "):
            res, _ = self.sign_in(typed, word)
            self.assertEqual((res.status, res.getheader("Location")), (303, "/"), typed)
        for typed in (word.upper(), word.title()):
            res, _ = self.sign_in(user, typed)
            self.assertEqual(res.getheader("Location"), "/login?error=1", typed)

    def test_the_right_details_open_the_page(self):
        res, _ = self.sign_in(TEST_ENV["MM_USER"], TEST_ENV["MM_PASSWORD"])
        self.assertEqual((res.status, res.getheader("Location")), (303, "/"))
        cookie = res.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        res, text = self.call("GET", "/", headers={"Cookie": cookie.split(";")[0]})
        self.assertEqual(res.status, 200)
        self.assertIn("Morning Move", text)
        self.assertIn("const DATA =", text)
        self.assertEqual(res.getheader("Cache-Control"), "no-store")

    def test_rewritten_paths_work_the_same_way(self):
        self.assertEqual(self.call("GET", "/api/app?route=page")[0].status, 303)
        res, _ = self.call("GET", "/api/app?route=page", headers={"Cookie": self.session()})
        self.assertEqual(res.status, 200)
        self.assertEqual(self.call("GET", "/api/app?route=status")[0].status, 401)

    def test_a_forged_or_expired_session_is_refused(self):
        cookie = self.session()
        name, value = cookie.split("=", 1)
        expires, mac = value.split(".")
        forged = f"{name}={int(expires) + 999999}.{mac}"
        self.assertEqual(self.call("GET", "/", headers={"Cookie": forged})[0].status, 303)
        old = self.app.new_session(now=time.time() - self.app.SESSION_SECONDS - 10)
        self.assertEqual(self.call("GET", "/", headers={"Cookie": f"{name}={old}"})[0].status, 303)
        self.assertEqual(self.call("GET", "/", headers={"Cookie": f"{name}=nonsense"})[0].status, 303)

    def test_signing_out_ends_the_session_cookie(self):
        res, _ = self.call("GET", "/logout", headers={"Cookie": self.session()})
        self.assertEqual(res.status, 303)
        self.assertIn("Max-Age=0", res.getheader("Set-Cookie"))

    def test_ask_claude_reports_not_set_up_without_a_key(self):
        cookie = self.session()
        res, text = self.call("GET", "/ask/status", headers={"Cookie": cookie})
        self.assertEqual(res.status, 200)
        self.assertIn('"ready": false', text)
        res, _ = self.call("POST", "/ask", '{"messages":[{"role":"user","content":"hi"}]}',
                           {"Content-Type": "application/json", "Cookie": cookie})
        self.assertEqual(res.status, 503)

    def test_uploading_exports_needs_a_sign_in_and_then_builds_a_plan(self):
        import plan_upload
        files = {}
        for kind, (filename, *_rest) in plan_upload.EXPORTS.items():
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", filename), encoding="utf-8") as f:
                files[kind] = f.read()
        body = json.dumps({"today": "2026-12-11", "files": files})
        res, text = self.call("POST", "/plan", body, {"Content-Type": "application/json"})
        self.assertEqual(res.status, 401)
        self.assertNotIn("pallets", text)
        signed = {"Content-Type": "application/json", "Cookie": self.session()}
        res, text = self.call("POST", "/plan", body, signed)
        self.assertEqual(res.status, 200)
        self.assertTrue(json.loads(text)["plan"]["pallets"])
        res, text = self.call("POST", "/api/app?route=plan", json.dumps({"today": "2026-12-11", "files": {}}), signed)
        self.assertEqual(res.status, 400)
        self.assertIn("Primarius inventory on hand", text)

    def test_nobody_can_sign_in_when_the_site_is_not_configured(self):
        for missing in TEST_ENV:
            saved = os.environ.pop(missing)
            try:
                res, _ = self.sign_in(TEST_ENV["MM_USER"], TEST_ENV["MM_PASSWORD"])
                self.assertEqual(res.getheader("Location"), "/login?error=1", missing)
            finally:
                os.environ[missing] = saved



class HostedDecisions(HostedServer):
    """Shared replies and approvals (Phase 1 of HANDOFF_OPTIMISTIC_UI.md), on an in-memory store."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import decision_store
        cls.ds = decision_store
        cat = cls.app.desk()["catalog"]
        cls.plan = cat["plan"]
        cls.split = next(i for i, o in cat["offers"].items() if o["can_split"] and o["cases"] >= 3)
        cls.whole = next((i for i, o in cat["offers"].items() if not o["can_split"] and o["cases"] >= 2), None)
        cls.cases = cat["offers"][cls.split]["cases"]

    def setUp(self):
        self.app._test_store[:] = [self.ds.MemoryStore()]
        self.addCleanup(self.app._test_store.clear)
        self.cookie = self.session()

    def write(self, base_rev=0, offer_id=None, reply="YES", approved=False, plan=None, cookie=True, by="mb"):
        body = {"plan": plan or self.plan, "offer_id": offer_id or self.split, "reply": reply,
                "approved": approved, "base_rev": base_rev, "by": by}
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = self.cookie
        res, text = self.call("POST", "/decisions", json.dumps(body), headers)
        return res.status, json.loads(text)

    def read(self, plan=None):
        res, text = self.call("GET", f"/decisions?plan={plan or self.plan}", headers={"Cookie": self.cookie})
        return res.status, json.loads(text)

    def test_refused_without_a_session(self):
        self.assertEqual(self.write(cookie=False)[0], 401)
        self.assertEqual(self.call("GET", f"/decisions?plan={self.plan}")[0].status, 401)
        self.assertEqual(self.call("POST", "/decisions/reset", json.dumps({"plan": self.plan}),
                                   {"Content-Type": "application/json"})[0].status, 401)

    def test_saved_and_read_back(self):
        status, body = self.write(reply=f"  yes   {self.cases - 1} ")
        self.assertEqual(status, 200)
        record = body["record"]
        self.assertEqual((record["reply"], record["approved"], record["rev"], record["by"]),
                         (f"YES {self.cases - 1}", False, 1, "MB"))
        status, body = self.write(base_rev=1, reply=f"YES {self.cases - 1}", approved=True)
        self.assertEqual((status, body["record"]["rev"], body["record"]["approved"]), (200, 2, True))
        status, body = self.read()
        self.assertEqual(status, 200)
        self.assertEqual(body["decisions"][self.split]["rev"], 2)
        res, _ = self.call("GET", f"/api/app?route=decisions&plan={self.plan}", headers={"Cookie": self.cookie})
        self.assertEqual((res.status, res.getheader("Cache-Control")), (200, "no-store"))

    def test_a_stale_base_rev_gets_the_current_record(self):
        self.write(reply="YES")
        status, body = self.write(base_rev=0, reply="PASS")
        self.assertEqual(status, 409)
        self.assertEqual((body["record"]["reply"], body["record"]["rev"]), ("YES", 1))
        status, body = self.write(base_rev=5, offer_id=self.split, reply="PASS")
        self.assertEqual(status, 409)

    def test_a_different_plan_is_gone(self):
        self.assertEqual(self.write(plan="2026-12-10-0000000000")[0], 410)
        self.assertEqual(self.read(plan="2026-12-10-0000000000")[0], 410)

    def test_replies_that_break_the_rules_are_refused(self):
        status, body = self.write(reply=f"YES {self.cases + 1}")
        self.assertEqual(status, 422)
        self.assertIn("more than", body["error"])
        self.assertEqual(self.write(reply="sure thing")[0], 422)
        self.assertEqual(self.write(reply="PASS", approved=True)[0], 422)
        self.assertEqual(self.write(reply="", approved=True)[0], 422)
        self.assertEqual(self.write(offer_id="PID000000-P-999")[0], 422)
        if self.whole:
            self.assertEqual(self.write(offer_id=self.whole, reply="YES 1")[0], 422)
        self.assertEqual(self.read()[1]["decisions"], {})

    def test_repeating_a_write_is_harmless(self):
        first = self.write(reply="YES", approved=True)
        again = self.write(base_rev=0, reply="yes", approved=True, by="ZZ")
        self.assertEqual(again, first)
        self.assertEqual(again[1]["record"]["rev"], 1)

    def test_a_cleared_reply_keeps_its_revision(self):
        self.write(reply="YES")
        status, body = self.write(base_rev=1, reply="")
        self.assertEqual((status, body["record"]["reply"], body["record"]["rev"]), (200, "", 2))

    def test_two_people_writing_the_same_offer_get_one_save_and_one_conflict(self):
        results = []
        go = threading.Barrier(8)

        def person(reply):
            go.wait()
            results.append(self.write(reply=reply)[0])

        people = [threading.Thread(target=person, args=(r,)) for r in ["YES", "PASS"] * 4]
        for t in people:
            t.start()
        for t in people:
            t.join()
        self.assertEqual(sorted(results).count(200) + sorted(results).count(409), 8)
        self.assertEqual(self.read()[1]["decisions"][self.split]["rev"], 1)
        winner = self.read()[1]["decisions"][self.split]["reply"]
        self.assertEqual(results.count(200), 4, winner)  # the winner's twin repeats the same value

    def test_reset_clears_everyone_and_keeps_revisions_moving(self):
        self.write(reply="YES", approved=True)
        res, text = self.call("POST", "/decisions/reset", json.dumps({"plan": self.plan, "by": "mb"}),
                              {"Content-Type": "application/json", "Cookie": self.cookie})
        self.assertEqual(res.status, 200)
        record = json.loads(text)["decisions"][self.split]
        self.assertEqual((record["reply"], record["approved"], record["rev"]), ("", False, 2))
        self.assertEqual(self.write(base_rev=1, reply="PASS")[0], 409)

    def test_missing_store_settings_turn_sharing_off(self):
        self.app._test_store.clear()
        for name in ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN", "KV_REST_API_URL", "KV_REST_API_TOKEN"):
            self.assertNotIn(name, os.environ)
        self.assertEqual(self.read()[0], 404)
        self.assertEqual(self.write()[0], 404)

    def test_a_store_that_does_not_answer_gives_503_and_the_page_still_opens(self):
        self.app._test_store[:] = [self.ds.RedisRestStore("http://127.0.0.1:9", "x", timeout=1)]
        self.assertEqual(self.read()[0], 503)
        status, body = self.write()
        self.assertEqual(status, 503)
        self.assertIn("Try again", body["error"])
        res, text = self.call("GET", "/", headers={"Cookie": self.cookie})
        self.assertEqual(res.status, 200)
        self.assertIn("const EMBEDDED =", text)

    def test_the_hosted_store_tries_a_failed_command_once_more(self):
        from http.server import BaseHTTPRequestHandler
        seen = []

        class Flaky(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                seen.append(self.headers["Authorization"])
                body = b'{"result":[]}' if len(seen) > 1 else b"busy"
                self.send_response(200 if len(seen) > 1 else 502)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Flaky)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        store = self.ds.RedisRestStore(f"http://127.0.0.1:{server.server_address[1]}", "tok", timeout=2)
        self.assertEqual(store.get_all(self.plan), {})
        self.assertEqual(seen, ["Bearer tok", "Bearer tok"])

    def test_bad_requests_are_refused(self):
        headers = {"Content-Type": "application/json", "Cookie": self.cookie}
        self.assertEqual(self.call("POST", "/decisions", "{nope", headers)[0].status, 400)
        self.assertEqual(self.call("POST", "/decisions", "x" * 5000, headers)[0].status, 413)
        self.assertEqual(self.call("POST", "/decisions", "{}", {"Cookie": self.cookie})[0].status, 415)
        self.assertEqual(self.write(base_rev=-1)[0], 400)

    def test_stored_records_hold_no_names_or_free_text(self):
        self.write(reply="YES", approved=True, by="Partner 012 <script>")
        record = self.read()[1]["decisions"][self.split]
        self.assertEqual(set(record), {"reply", "approved", "rev", "at", "by"})
        self.assertRegex(record["by"], r"^[A-Z]{0,4}$")
        self.assertNotIn("Partner", json.dumps(record))


if __name__ == "__main__":
    unittest.main()
