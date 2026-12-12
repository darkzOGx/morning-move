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


class HostedSignIn(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
