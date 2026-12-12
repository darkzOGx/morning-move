"""Checks for building a plan from uploaded exports. Run:  python -m unittest -v"""
import csv
import io
import json
import os
import re
import shutil
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import ask_claude
import plan_upload

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = "2026-12-11"


def sample_files():
    files = {}
    for kind, (filename, *_rest) in plan_upload.EXPORTS.items():
        with open(os.path.join(HERE, "data", filename), encoding="utf-8") as f:
            files[kind] = f.read()
    return files


def only_columns(text, columns):
    """What the page does before uploading: keep only the columns the planner reads."""
    rows = list(csv.DictReader(io.StringIO(text)))
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=[c for c in columns if c in rows[0]], extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


class BuildFromUploads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = os.path.join(HERE, "outputs_test")
        cls.addClassCleanup(shutil.rmtree, out, True)
        import datetime as dt
        page = ask_claude.build_page(dt.date(2026, 12, 11), os.path.join(HERE, "data"),
                                     os.path.join(HERE, "rules", "product_rules.csv"), out)
        cls.expected = json.loads(ask_claude.plan_context(page))
        cls.files = sample_files()

    def test_uploaded_exports_give_the_same_plan_as_the_script(self):
        self.assertEqual(plan_upload.build_plan_from_uploads(self.files, DAY), self.expected)

    def test_trimmed_exports_give_the_same_plan_and_carry_no_partner_names(self):
        trimmed = {kind: only_columns(self.files[kind], required + optional)
                   for kind, (_, _, required, optional) in plan_upload.EXPORTS.items()}
        self.assertNotIn("label", trimmed["partners"].splitlines()[0])
        self.assertNotIn("Partner 001", trimmed["partners"])
        self.assertEqual(plan_upload.build_plan_from_uploads(trimmed, DAY), self.expected)

    def test_a_different_date_gives_a_different_plan(self):
        later = plan_upload.build_plan_from_uploads(self.files, "2026-12-12")
        self.assertEqual(later["iso"], "2026-12-12")
        self.assertNotEqual(later["fingerprint"], self.expected["fingerprint"])

    def test_a_missing_export_is_named_in_plain_words(self):
        files = dict(self.files)
        del files["delivery"]
        with self.assertRaises(plan_upload.UploadError) as caught:
            plan_upload.build_plan_from_uploads(files, DAY)
        self.assertIn("Delivery sheets for the day", str(caught.exception))

    def test_a_missing_column_is_named(self):
        files = dict(self.files)
        files["inventory"] = files["inventory"].replace("cases_on_hand", "cases", 1)
        with self.assertRaises(plan_upload.UploadError) as caught:
            plan_upload.build_plan_from_uploads(files, DAY)
        self.assertIn("cases_on_hand", str(caught.exception))

    def test_a_bad_date_or_an_empty_file_is_refused(self):
        with self.assertRaises(plan_upload.UploadError):
            plan_upload.build_plan_from_uploads(self.files, "next Friday")
        files = dict(self.files, orders=self.files["orders"].splitlines()[0] + "\n")
        with self.assertRaises(plan_upload.UploadError):
            plan_upload.build_plan_from_uploads(files, DAY)

    def test_a_bad_value_inside_a_file_is_reported_not_crashed(self):
        files = dict(self.files)
        files["inventory"] = files["inventory"].replace("2026-12-10", "10/12/26")
        code, kind, text = plan_upload.handle_upload(json.dumps({"today": DAY, "files": files}))
        self.assertIn(code, (200, 400))  # either it plans around the bad date or says why not
        if code == 400:
            self.assertEqual(kind, "text/plain")

    def test_the_page_trims_to_the_same_columns_the_planner_needs(self):
        with open(os.path.join(HERE, "desk_template.html"), encoding="utf-8") as f:
            page = f.read()
        block = page[page.index("const EXPORTS={"):page.index("const localDay")]
        for kind, (_, name, required, optional) in plan_upload.EXPORTS.items():
            line = next(l for l in block.splitlines() if l.strip().startswith(kind + ":"))
            listed = re.findall(r'"([a-z_]+)"', line.split("[", 2)[2])
            self.assertEqual(sorted(listed), sorted(required + optional), kind)
            self.assertIn(name, line)
            self.assertNotIn("label", listed)

    def test_claude_answers_from_the_uploaded_plan_when_the_page_sends_one(self):
        other = dict(self.expected, iso="2026-12-12")
        self.assertIn('"iso":"2026-12-12"', plan_upload.plan_text_from({"plan": other}, "fallback"))
        self.assertEqual(plan_upload.plan_text_from({}, "fallback"), "fallback")
        self.assertEqual(plan_upload.plan_text_from({"plan": {"pallets": "x"}}, "fallback"), "fallback")


class UploadOverHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ask_claude.make_handler("<html></html>", "{}"))
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    def post(self, path, body, kind="application/json"):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": kind})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_the_local_helper_builds_a_plan_from_an_upload(self):
        code, text = self.post("/plan", {"today": DAY, "files": sample_files()})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(text)["plan"]["pallets"])

    def test_the_local_helper_explains_a_bad_upload(self):
        code, text = self.post("/plan", {"today": DAY, "files": {}})
        self.assertEqual(code, 400)
        self.assertIn("Primarius inventory on hand", text)
        self.assertEqual(self.post("/plan", {"today": DAY, "files": {}}, "text/plain")[0], 415)

    def test_a_question_uses_the_plan_the_page_sent(self):
        seen = {}

        def fake(context, messages, state):
            seen["context"] = context
            yield "ok"

        plan = {"iso": "2026-12-12", "pallets": [], "summary": {}}
        with mock.patch.object(ask_claude, "readiness", lambda: (True, "")), \
                mock.patch.object(ask_claude, "stream_reply", fake):
            code, _ = self.post("/ask", {"messages": [{"role": "user", "content": "Hi"}], "plan": plan})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(seen["context"]), plan)


if __name__ == "__main__":
    unittest.main()
