"""Optional developer checks. Run python check_desk.py with Playwright and Chromium installed."""
import csv
from pathlib import Path
import tempfile
import unittest

from playwright.sync_api import sync_playwright

import morning_move as mm
from test_morning_move import fresh_plan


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


if __name__ == "__main__":
    unittest.main()
