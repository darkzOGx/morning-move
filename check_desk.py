"""Optional developer checks. Run python check_desk.py with Playwright and Chromium installed."""
import csv
from pathlib import Path
import tempfile
import unittest

from playwright.sync_api import expect, sync_playwright

import morning_move as mm
from test_morning_move import fresh_plan, judged, reply_cases


class ApprovalDesk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.file = Path(folder.name) / "desk.html"
        _, plan = fresh_plan()
        mm.write_desk(plan, cls.file, Path(__file__).with_name("desk_template.html"))
        runtime = sync_playwright().start()
        cls.addClassCleanup(runtime.stop)
        cls.browser = runtime.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(offline=True)
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.set_default_timeout(3000)
        self.page.goto(self.file.as_uri())

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def button(self, action):
        return self.page.locator(f'button[data-action="{action}"]:visible').first

    def area(self, name):
        self.page.locator(f'nav a[href="#{name}"]').click()

    def test_page_and_planner_agree_on_every_shared_reply_case(self):
        got = self.page.evaluate("""cases => cases.map(c => {
            const r = state({p: {canSplit: c.can_split}, o: {cases: c.offered}},
                            {reply: c.reply, approved: c.approved});
            return [r.invalid ? "invalid" : r.s, r.n];
        })""", reply_cases())
        for case, page in zip(reply_cases(), got):
            with self.subTest(reply=case["reply"], can_split=case["can_split"]):
                self.assertEqual(tuple(page), (case["expect_state"], case["expect_n"]))
                self.assertEqual(tuple(page), judged(case))

    def test_accessibility_keyboard_and_saved_preferences(self):
        p = self.page
        self.button("all").click()
        self.button("approve").click()
        saved = p.evaluate("localStorage.getItem(KEY)")
        opener = self.button("accessibility")
        opener.press("Enter")
        dialog = p.get_by_role("dialog", name="Accessibility", exact=True)
        size = dialog.get_by_label("Text size", exact=True)
        size.select_option("115")
        p.press("#high-contrast", "Space")
        p.press("#more-spacing", "Space")
        p.keyboard.press("Escape")
        self.assertFalse(dialog.is_visible())
        self.assertTrue(opener.evaluate("el => el === document.activeElement"))

        p.reload()
        opener.press("Space")
        self.assertEqual(size.input_value(), "115")
        self.assertTrue(p.is_checked("#high-contrast"))
        self.assertTrue(p.is_checked("#more-spacing"))
        self.assertEqual(p.evaluate("localStorage.getItem(KEY)"), saved)
        other = p.evaluate("Object.keys(localStorage).filter(k => k !== KEY).map(k => localStorage[k])")
        self.assertNotRegex(str(other), r"PID487185|P-040")
        p.press("#reset-display", "Enter")
        self.assertEqual(size.input_value(), "100")
        self.assertFalse(p.is_checked("#high-contrast"))
        self.assertFalse(p.is_checked("#more-spacing"))
        dialog.get_by_role("button", name="Done").press("Enter")
        self.assertFalse(dialog.is_visible())
        p.reload()
        self.assertEqual(p.inner_text("#pulls .qty"), "11")

    def test_accessibility_phone_reflow_and_print_layout(self):
        p = self.page

        def paper():
            p.emulate_media(media="print")
            bounds = p.locator("#sheet").bounding_box()
            p.emulate_media(media="screen")
            return bounds

        p.set_viewport_size({"width": 360, "height": 740})
        original = paper()
        self.assertIsNotNone(original)
        label = p.locator(".entry strong").first
        normal = label.bounding_box()["height"]
        self.button("accessibility").click()
        p.select_option("#text-size", "130")
        self.assertGreater(label.bounding_box()["height"], normal)
        p.check("#high-contrast")
        p.check("#more-spacing")
        self.assertTrue(p.eval_on_selector("#accessibility", "el => el.scrollWidth <= el.clientWidth"))
        p.get_by_role("button", name="Done", exact=True).click()
        self.assertEqual(paper(), original)
        self.button("pick").click()
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360)
        for area in ("offers", "check", "home", "confirm"):
            self.area(area)
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360)

    def test_case_breakdowns_follow_partial_reply_approval_and_pass(self):
        p = self.page

        def breakdown(metric, cases, records):
            card = p.locator(f"#other .stats button[data-metric={metric}]")
            self.assertRegex(card.inner_text().replace(",", ""), rf"(?<!\d){cases}(?!\d)")
            card.click()
            self.assertTrue(p.is_visible("#modal"))
            rows = p.locator("#modal .breakdown-row:visible")
            counts = rows.evaluate_all("rows => rows.map(row => Number(row.dataset.cases))")
            self.assertEqual((len(counts), sum(counts)), (records, cases), metric)
            p.keyboard.press("Escape")
            return sorted(counts)

        self.button("some").click()
        p.fill("#qty", "8")
        p.press("#qty", "Enter")
        self.area("home")
        self.assertEqual(breakdown("free", 14, 2), [3, 11])
        breakdown("pending", 1232, 52)
        breakdown("accepted", 8, 1)
        breakdown("approved", 0, 0)

        self.area("offers")
        self.button("approve").click()
        self.button("next").click()
        self.button("pass").click()
        self.area("home")
        # The pass and the partial reply release cases from the same pallet.
        self.assertEqual(breakdown("free", 22, 2), [11, 11])
        breakdown("pending", 1224, 51)
        breakdown("accepted", 0, 0)
        breakdown("approved", 8, 1)

    def test_summary_breakdown_search_and_back_on_phone(self):
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        self.button("summary").press("Enter")
        pending = p.locator("#modal .stats button[data-metric=pending]")
        pending.press("Enter")
        p.locator("#modal input[type=search]").fill("PID487185")
        rows = p.locator("#modal .breakdown-row:visible")
        self.assertCountEqual(rows.evaluate_all("rows => rows.map(row => row.dataset.cases)"), ["11", "8"])
        self.assertIn("19 cases", p.inner_text("#modal output"))
        self.assertTrue(p.eval_on_selector("#modal", "el => el.scrollWidth <= el.clientWidth"))
        rows.first.press("Enter")
        self.assertIn("P-040", p.inner_text("#dialog-title"))
        self.button("back-dialog").press("Enter")
        self.assertEqual(p.input_value("#modal input[type=search]"), "PID487185")
        self.assertTrue(rows.first.evaluate("el => el === document.activeElement"))
        self.button("back-dialog").press("Enter")
        self.assertTrue(pending.is_visible())
        p.keyboard.press("Escape")
        self.assertTrue(self.button("summary").evaluate("el => el === document.activeElement"))

    def test_breakdowns_separate_queue_plan_and_loading_checks(self):
        p = self.page
        p.fill("#search", "PID487185")
        p.click("#total")
        rows = p.locator("#modal .breakdown-row")
        self.assertEqual(rows.count(), 2)
        p.keyboard.press("Escape")
        self.button("summary").click()
        for key, records, cases in [
            ("plan", 36, 1254), ("weight", 36, 1254), ("partners", 21, 1243),
            ("pending", 53, 1243), ("gap", 16, 540), ("urgent", 7, 41),
        ]:
            with self.subTest(key=key):
                p.locator(f"#modal [data-metric={key}]").first.click()
                counts = rows.evaluate_all("rows => rows.map(row => Number(row.dataset.cases))")
                self.assertEqual((len(counts), sum(counts)), (records, cases))
                self.button("back-dialog").click()
        p.keyboard.press("Escape")
        self.assertEqual(p.input_value("#search"), "PID487185")
        self.area("home")
        p.click("#other .line [data-metric=pending]")
        self.assertEqual(rows.count(), 3)
        self.assertIn("33 cases", p.inner_text("#modal .breakdown-total"))
        self.assertEqual(rows.evaluate_all("rows => [...new Set(rows.map(r => r.dataset.pid))]"), ["PID487585"])
        self.assertIsNone(p.evaluate("localStorage.getItem(KEY)"))

    def test_partial_reply_to_paper_and_spreadsheet(self):
        p = self.page
        self.button("some").click()
        for value in ("0", "-1", "12", "4.5", "1e1"):
            p.fill("#qty", value)
            p.locator("#quantity button").first.click()
            self.assertIn("whole number", p.inner_text("#qty-error"))
        p.fill("#qty", "8")
        p.keyboard.down("Enter")
        p.keyboard.down("Enter")
        p.keyboard.up("Enter")
        self.assertEqual(p.locator("#pulls").count(), 0)
        self.assertIn("accepted 8 cases", p.inner_text("#reply-area"))
        self.button("approve").click()
        p.reload()
        self.area("home")
        self.assertIn("3 cases free · 8 reserved", p.inner_text("#other"))
        self.area("confirm")
        self.assertEqual(p.inner_text("#pulls .qty"), "8")
        self.assertEqual(p.locator("#sheet .hold td.qty").count(), 7)
        with p.expect_download() as download:
            self.button("export").click()
        with open(download.value.path(), newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        pulls, waiting, _, errors = mm.apply_decisions(fresh_plan()[1], rows)
        self.assertEqual((errors, waiting), ([], []))
        self.assertEqual([(o["partner_id"], o["accepted"]) for _, o in pulls], [("P-040", 8)])

    def test_search_stays_on_partner_and_uses_original_draft_order(self):
        p = self.page
        p.fill("#search", "P-009")
        p.select_option("#filter", "pending")
        self.assertIn("Draft item 2", p.text_content("#detail"))
        self.button("draft").click()
        self.assertIn("2. MIXED PRODUCE BOX: 8 cases", p.input_value("#draft"))
        p.keyboard.press("Escape")
        self.button("pass").click()
        self.button("next-open").click()
        self.assertIn("P-009", p.inner_text("#reply-area"))
        self.assertEqual(p.input_value("#filter"), "pending")
        self.area("home")
        self.assertIn("8 cases free · 11 reserved", p.inner_text("#other"))

    def test_double_click_never_approves_an_extra_row(self):
        p = self.page
        self.button("all").dblclick(position={"x": 35, "y": 36})
        self.assertEqual(p.locator("#pulls").count(), 0)
        self.button("next").click()
        self.button("all").click()
        self.area("confirm")
        self.button("approve").dblclick()
        self.assertEqual(p.locator("#pulls td.qty").count(), 1)
        self.assertEqual(p.inner_text("#pulls .qty"), "11")

    def test_phone_can_reverse_a_reply_and_return_to_the_queue(self):
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        self.button("pick").click()
        self.button("all").click()
        self.button("approve").click()
        self.button("undo").click()
        self.button("clear-reply").click()
        self.button("return").click()
        self.assertTrue(p.is_visible("#search"))
        self.assertEqual(p.locator("#pulls").count(), 0)
        for area in ("check", "offers", "home", "confirm"):
            self.area(area)
            self.assertLessEqual(p.evaluate("document.body.scrollWidth"), 360)

    def load(self, text):
        self.page.set_input_files("#load-file", {"name": "decisions.csv", "mimeType": "text/csv",
                                                 "buffer": text.encode("utf-8")})

    def test_decisions_saved_on_one_device_load_on_another(self):
        p = self.page
        self.button("some").click()
        p.fill("#qty", "8")
        p.locator("#quantity button").first.click()
        self.button("approve").click()
        self.button("menu").click()
        with p.expect_download() as download:
            self.button("export").click()
        with open(download.value.path(), encoding="utf-8") as f:
            saved = f.read()

        other = self.browser.new_page(offline=True)   # a second device: nothing recorded yet
        self.addCleanup(other.close)
        other.on("pageerror", lambda e: self.errors.append(str(e)))
        other.goto(self.file.as_uri())
        self.assertEqual(other.locator("#pulls").count(), 0)
        other.set_input_files("#load-file", {"name": "decisions.csv", "mimeType": "text/csv",
                                             "buffer": saved.encode("utf-8")})
        self.assertIn("1 decision", other.inner_text("#modal"))
        self.assertEqual(other.locator("#pulls").count(), 0)      # nothing changes before confirming
        other.locator('button[data-action="confirm-load"]').click()
        other.locator('nav a[href="#confirm"]').click()
        self.assertEqual(other.inner_text("#pulls .qty"), "8")
        other.reload()                                              # and it is saved on that device
        other.locator('nav a[href="#confirm"]').click()
        self.assertEqual(other.inner_text("#pulls .qty"), "8")

    def test_loading_refuses_rows_that_do_not_fit_this_plan(self):
        p = self.page
        offers = [o for _, o in mm.all_offers(fresh_plan()[1])]
        a, b, c = offers[0], offers[1], offers[2]
        head = "offer_id,cases_offered,reply,staff_approved\r\n"
        self.load(head
                  + f"{a['offer_id']},{a['cases']},YES {a['cases'] + 1},yes\r\n"   # more than offered
                  + f"{b['offer_id']},{b['cases'] + 5},YES,yes\r\n"                # plan changed
                  + "PID000000-P-999,4,YES,yes\r\n"                                 # not in this plan
                  + f"{c['offer_id']},{c['cases']},PASS,yes\r\n")                   # a pass is never approved
        text = p.inner_text("#modal")
        self.assertIn("1 decision", text)
        self.assertIn("0 approved", text)
        for reason in ("quantity has changed", "not in this morning", "not a valid quantity"):
            self.assertIn(reason, text)
        self.button("confirm-load").click()
        self.area("confirm")
        self.assertEqual(p.locator("#pulls").count(), 0)

        self.load("pallet,cases\r\nPID1,4\r\n")
        # The file is read asynchronously, so wait for the dialog to change.
        expect(p.locator("#modal")).to_contain_text("not a Morning Move decisions.csv")

    def test_touch_controls_are_at_least_44_pixels_tall_on_a_phone(self):
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        self.button("pick").click()
        small = p.evaluate("""() => [...document.querySelectorAll(
            '.link, .icon-btn, .btn, .filter select, .search input')]
            .filter(el => el.getBoundingClientRect().width > 0 && !el.closest('dialog'))
            .filter(el => el.getBoundingClientRect().height < 43.5)
            .map(el => (el.getAttribute('aria-label') || el.textContent.trim()).slice(0, 30))""")
        self.assertEqual(small, [])
        for area in ("offers", "check", "home", "confirm"):
            self.area(area)
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360)

    def test_the_standalone_pull_sheet_reads_on_a_phone_and_prints_in_full(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        _, plan = fresh_plan()
        offers = [o for _, o in mm.all_offers(plan)]
        rows = [{"offer_id": o["offer_id"], "reply": "YES", "staff_approved": "yes"} for o in offers[::3]]
        pulls, _, _, errors = mm.apply_decisions(plan, rows)
        self.assertEqual(errors, [])
        sheet = Path(folder.name) / "pull_sheet.html"
        mm.write_pull_sheet(plan, pulls, sheet)

        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        p.goto(sheet.as_uri())
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360)
        self.assertEqual(p.evaluate("""() => [...document.querySelectorAll('.ps td')]
            .filter(td => td.getBoundingClientRect().width > 0)
            .filter(td => td.getBoundingClientRect().right > 361 || parseFloat(getComputedStyle(td).fontSize) < 12)
            .length"""), 0)
        first = p.locator(".ps tbody tr:not(.zone)").first.inner_text()
        self.assertIn(pulls[0][1]["partner_id"], first)
        self.assertFalse(p.locator(".ps .tick").first.is_visible())
        self.assertTrue(p.locator(".screen-note").is_visible())

        p.emulate_media(media="print")                      # paper keeps the full table
        self.assertTrue(p.locator(".ps .tick").first.is_visible())
        self.assertTrue(p.locator(".ps thead").first.is_visible())
        self.assertFalse(p.locator(".screen-note").is_visible())
        self.assertEqual(p.locator(".ps td.ini:visible").count(), len(pulls) + 7)


if __name__ == "__main__":
    unittest.main()
