"""Checks for the Ask Claude helper. Run:  python -m unittest -v

Claude itself is replaced by a stand-in, so no key or network is needed.
"""
import datetime as dt
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import ask_claude
import decision_store

HERE = os.path.dirname(os.path.abspath(__file__))
TODAY = dt.date(2026, 12, 11)


class AskClaudeHelper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = os.path.join(HERE, "outputs_test")
        cls.addClassCleanup(shutil.rmtree, out, True)
        cls.desk = ask_claude.build_page(TODAY, os.path.join(HERE, "data"),
                                         os.path.join(HERE, "rules", "product_rules.csv"), out)
        cls.context = ask_claude.plan_context(cls.desk)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ask_claude.make_handler(cls.desk, cls.context))
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    def post(self, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(self.url + "/ask", data=data, headers={"Content-Type": kind})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def ready(self):
        return mock.patch.object(ask_claude, "readiness", lambda: (True, ""))

    def test_the_page_is_served_with_the_ask_claude_section(self):
        with urllib.request.urlopen(self.url + "/", timeout=10) as r:
            page = r.read().decode()
        self.assertIn("Ask Claude", page)
        self.assertIn('data-action="ask-example"', page)

    def test_the_plan_sent_to_claude_has_no_partner_names_or_keys(self):
        plan = json.loads(self.context)
        self.assertTrue(plan["pallets"])
        for n in range(1, 96):
            self.assertNotIn(f"Partner {n:03d}", self.context)
        self.assertNotIn("sk-ant", self.desk)

    def test_status_says_why_when_no_key_is_set(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
            with urllib.request.urlopen(self.url + "/ask/status", timeout=10) as r:
                status = json.loads(r.read())
            code, text = self.post({"messages": [{"role": "user", "content": "Hello"}]})
        self.assertFalse(status["ready"])
        self.assertEqual(code, 503)
        self.assertIn("ANTHROPIC_API_KEY", status["reason"] + text)

    def test_an_answer_streams_back_and_claude_gets_the_plan_and_page_state(self):
        seen = {}

        def fake(context, messages, state):
            seen.update(context=context, messages=messages, state=state)
            yield "Start with "
            yield "the cooler."

        with self.ready(), mock.patch.object(ask_claude, "stream_reply", fake):
            code, text = self.post({"messages": [{"role": "user", "content": "What first?"}],
                                    "state": {"totals": {"free": 3}}})
        self.assertEqual((code, text), (200, "Start with the cooler."))
        self.assertEqual(seen["context"], self.context)
        self.assertEqual(seen["messages"], [{"role": "user", "content": "What first?"}])
        self.assertEqual(seen["state"], {"totals": {"free": 3}})

    def test_a_failure_while_answering_is_shown_in_the_chat(self):
        def broken(context, messages, state):
            yield "Part of an answer"
            raise RuntimeError("connection dropped")

        with self.ready(), mock.patch.object(ask_claude, "stream_reply", broken):
            code, text = self.post({"messages": [{"role": "user", "content": "Hi"}]})
        self.assertEqual(code, 200)
        self.assertIn("Part of an answer", text)
        self.assertIn("[Claude could not answer: connection dropped]", text)

    def test_malformed_requests_are_refused(self):
        with self.ready():
            self.assertEqual(self.post({"messages": []})[0], 400)
            self.assertEqual(self.post({"messages": [{"role": "assistant", "content": "Hi"}]})[0], 400)
            self.assertEqual(self.post({"messages": [{"role": "system", "content": "Hi"}]})[0], 400)
            self.assertEqual(self.post(b"not json")[0], 400)
            self.assertEqual(self.post({"messages": [{"role": "user", "content": "Hi"}]}, "text/plain")[0], 415)

    def test_long_chats_and_long_messages_are_trimmed(self):
        turns = []
        for i in range(40):
            turns += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
        turns.append({"role": "user", "content": "x" * 9000})
        kept = ask_claude.clean_messages(turns)
        self.assertLessEqual(len(kept), ask_claude.MAX_TURNS)
        self.assertEqual(kept[0]["role"], "user")
        self.assertEqual(len(kept[-1]["content"]), ask_claude.MAX_CHARS)

    def test_the_instructions_keep_claude_inside_the_food_bank_rules(self):
        text = ask_claude.INSTRUCTIONS
        for phrase in ("Never say that food is safe or unsafe", "cannot send messages",
                       "Partners appear only as IDs", "Never invent"):
            self.assertIn(phrase, text)

    def test_without_a_store_shared_decisions_are_off(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(self.url + "/decisions?plan=x", timeout=10)
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()

    def test_shared_decisions_survive_a_restart_of_the_helper(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, ".shared_decisions.json")
        cat = decision_store.catalog(self.desk)
        offer = next(iter(cat["offers"]))

        def serve():
            server = ThreadingHTTPServer(("127.0.0.1", 0), ask_claude.make_handler(
                self.desk, self.context, decision_store.FileStore(path)))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            return f"http://127.0.0.1:{server.server_address[1]}"

        body = json.dumps({"plan": cat["plan"], "offer_id": offer, "reply": "PASS", "base_rev": 0}).encode()
        req = urllib.request.Request(serve() + "/decisions", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(json.loads(r.read())["record"]["rev"], 1)
        with urllib.request.urlopen(serve() + "/decisions?plan=" + cat["plan"], timeout=10) as r:
            self.assertEqual(json.loads(r.read())["decisions"][offer]["reply"], "PASS")


if __name__ == "__main__":
    unittest.main()
