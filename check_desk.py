"""Optional developer checks. Run python check_desk.py with Playwright and Chromium installed."""
import csv
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest

from playwright.sync_api import expect, sync_playwright

import ask_claude
import decision_store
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

    def test_two_tabs_opened_from_disk_share_one_set_of_decisions(self):
        context = self.browser.new_context(offline=True)
        self.addCleanup(context.close)
        first, other = context.new_page(), context.new_page()
        for page in (first, other):
            page.on("pageerror", lambda e: self.errors.append(str(e)))
            page.goto(self.file.as_uri())
        offer = first.evaluate("offers[current].o.id")
        first.locator('button[data-action="pass"]:visible').first.click()
        other.wait_for_function("id => decisions[id] && decisions[id].reply === 'PASS'", arg=offer)
        expect(other.locator("#reply-area")).to_contain_text("passed")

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



class SharedDesk(unittest.TestCase):
    """The page served over http with a shared store: optimistic replies, rollback, approvals."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        path = Path(folder.name) / "desk.html"
        _, plan = fresh_plan()
        mm.write_desk(plan, path, Path(__file__).with_name("desk_template.html"))
        desk = path.read_text(encoding="utf-8")
        cls.plan = decision_store.catalog(desk)["plan"]
        cls.store = decision_store.MemoryStore()
        server = ThreadingHTTPServer(("127.0.0.1", 0), ask_claude.make_handler(
            desk, ask_claude.plan_context(desk), cls.store))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        cls.url = f"http://127.0.0.1:{server.server_address[1]}/"
        runtime = sync_playwright().start()
        cls.addClassCleanup(runtime.stop)
        cls.browser = runtime.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.store.plans = {}
        self.held = []
        self.errors = []
        self.page = self.open()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def open(self, initials="MB", before=""):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        if initials is not None:
            context.add_init_script(f"localStorage.setItem('morning-move-initials', {json.dumps(initials)})")
        if before:
            context.add_init_script(before)
        page = context.new_page()
        page.set_default_timeout(4000)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.goto(self.url)
        page.wait_for_function("sync === true")
        return page

    def hold_writes(self, page=None):
        """Keep every POST /decisions waiting until release() is called."""
        (page or self.page).route("**/decisions", lambda route: self.held.append(route)
                                  if route.request.method == "POST" else route.continue_())

    def release(self):
        while self.held:
            self.held.pop(0).continue_()

    def wait_until(self, check, page=None, seconds=5):
        end = time.time() + seconds
        while not check():
            if time.time() > end:
                self.fail("timed out waiting")
            (page or self.page).wait_for_timeout(50)

    def button(self, action, page=None):
        return (page or self.page).locator(f'button[data-action="{action}"]:visible').first

    def current(self, page=None):
        return (page or self.page).evaluate("offers[current].o.id")

    def stored(self, offer_id):
        return self.store.get_all(self.plan).get(offer_id)

    def saved_for_everyone(self, page=None):
        expect((page or self.page).locator("#saved")).to_have_text("Saved for everyone")

    def test_a_reply_shows_before_the_server_answers_then_saves(self):
        p, offer = self.page, self.current()
        self.hold_writes()
        self.button("all").click()
        expect(p.locator("#reply-area")).to_contain_text("accepted")
        expect(p.locator("#reply-area .saving")).to_be_visible()
        expect(p.locator("#saved")).to_have_text("Saving…")
        self.wait_until(lambda: self.held)
        self.assertIsNone(self.stored(offer))
        self.release()
        self.saved_for_everyone()
        record = self.stored(offer)
        self.assertEqual((record["reply"], record["rev"], record["by"]), ("YES", 1, "MB"))
        expect(p.locator("#reply-area .saving")).to_have_count(0)

    def test_someone_else_changing_the_offer_first_is_rolled_back_with_a_message(self):
        p, offer = self.page, self.current()
        self.store.put(self.plan, offer, {"reply": "PASS", "approved": False, "at": "", "by": "ZZ"}, 0)
        self.button("all").click()
        expect(p.locator("#toast")).to_contain_text("ZZ changed this first")
        expect(p.locator("#reply-area")).to_contain_text("passed")
        self.saved_for_everyone()
        self.assertEqual(self.stored(offer)["reply"], "PASS")

    def test_a_refused_reply_is_rolled_back_with_the_reason(self):
        p = self.page
        p.route("**/decisions", lambda route: route.fulfill(
            status=422, content_type="application/json", body='{"error":"Reply is more than the 4 cases offered."}')
            if route.request.method == "POST" else route.continue_())
        self.button("all").click()
        expect(p.locator("#toast")).to_contain_text("more than the 4 cases")
        expect(p.locator("#reply-area")).to_contain_text("What did")

    def test_an_unsent_change_survives_a_reload_and_sends_when_the_server_answers(self):
        p, offer = self.page, self.current()
        p.route("**/decisions", lambda route: route.abort() if route.request.method == "POST" else route.continue_())
        self.button("pass").click()
        expect(p.locator("#saved")).to_have_text("Not saved yet — retrying")
        p.reload()
        p.wait_for_function("sync === true")
        p.evaluate("id => pick(byId.get(id))", offer)
        expect(p.locator("#reply-area")).to_contain_text("passed")
        self.assertIsNone(self.stored(offer))
        p.unroute("**/decisions")
        p.evaluate("dispatchEvent(new Event('online'))")
        self.saved_for_everyone()
        self.assertEqual(self.stored(offer)["reply"], "PASS")

    def test_approve_then_a_quick_undo_ends_not_approved(self):
        p, offer = self.page, self.current()
        self.button("all").click()
        self.saved_for_everyone()
        self.hold_writes()
        self.button("approve").click()
        self.wait_until(lambda: len(self.held) == 1)
        p.wait_for_timeout(500)                      # the stray-double-click guard
        self.assertEqual(p.evaluate("savingApprovals()"), 1)
        p.evaluate("id => change(byId.get(id), 'YES', false)", offer)   # undo while the approval is in flight
        self.release()
        self.wait_until(lambda: self.held)           # the undo waited for the approval's answer
        self.release()
        self.saved_for_everyone()
        record = self.stored(offer)
        self.assertEqual((record["approved"], record["rev"]), (False, 3))

    def test_an_approval_reaches_the_pull_sheet_only_once_saved(self):
        p = self.page
        self.button("all").click()
        self.saved_for_everyone()
        self.hold_writes()
        self.button("approve").click()
        self.wait_until(lambda: self.held)
        expect(p.locator("#reply-area button[data-action=approve]")).to_have_text("Saving…")
        expect(p.locator("#pulls")).to_have_count(0)
        expect(p.locator("#saving-note")).to_contain_text("1 approval change still saving")
        p.locator('nav a[href="#confirm"]').click()
        self.button("print").click()
        expect(p.get_by_role("dialog")).to_contain_text("Approvals are still saving")
        p.keyboard.press("Escape")
        self.release()
        self.saved_for_everyone()
        expect(p.locator("#pulls tbody tr:not(.zone)")).to_have_count(1)
        expect(p.locator("#saving-note")).to_have_count(0)

    def test_an_undo_leaves_the_pull_sheet_at_once(self):
        p = self.page
        self.button("all").click()
        self.saved_for_everyone()
        self.button("approve").click()
        self.saved_for_everyone()
        expect(p.locator("#pulls tbody tr:not(.zone)")).to_have_count(1)
        self.hold_writes()
        p.wait_for_timeout(500)
        self.button("undo").click()
        expect(p.locator("#pulls")).to_have_count(0)
        self.release()
        self.saved_for_everyone()

    def test_reset_needs_the_typed_word_and_clears_everyone(self):
        p, offer = self.page, self.current()
        self.button("all").click()
        self.saved_for_everyone()
        self.button("menu").click()
        self.button("reset").click()
        expect(p.get_by_role("dialog")).to_contain_text("for everyone using the shared desk")
        self.button("confirm-reset").click()
        self.assertEqual(self.stored(offer)["reply"], "YES")
        p.fill("#reset-word", "reset")
        self.button("confirm-reset").click()
        expect(p.locator("#toast")).to_contain_text("cleared for everyone")
        self.assertEqual((self.stored(offer)["reply"], self.stored(offer)["rev"]), ("", 2))

    def test_initials_are_asked_once_and_saved_with_each_change(self):
        p = self.open(initials=None)
        dialog = p.get_by_role("dialog", name="Your initials")
        expect(dialog).to_be_visible()
        p.fill("#initials-input", "jd")
        p.keyboard.press("Enter")
        expect(dialog).to_be_hidden()
        offer = self.current(p)
        self.button("pass", p).click()
        self.saved_for_everyone(p)
        self.assertEqual(self.stored(offer)["by"], "JD")
        p.reload()
        p.wait_for_function("sync === true")
        expect(p.get_by_role("dialog")).to_be_hidden()

    def test_a_reply_made_on_one_page_appears_on_another_without_a_reload(self):
        other = self.open()
        offer = self.current()
        self.assertEqual(self.current(other), offer)
        self.button("pass").click()
        self.saved_for_everyone()
        other.evaluate("dispatchEvent(new Event('focus'))")
        expect(other.locator("#reply-area")).to_contain_text("MB just changed this offer: PASS.")
        expect(other.locator("#reply-area")).to_contain_text("passed")

    def test_a_refresh_never_overwrites_a_change_still_being_sent(self):
        other = self.open()
        offer = self.current()
        self.button("pass").click()
        self.saved_for_everyone()
        self.hold_writes(other)
        self.button("all", other).click()
        self.wait_until(lambda: self.held, other)
        other.evaluate("pullShared()")
        other.wait_for_timeout(200)
        expect(other.locator("#reply-area")).to_contain_text("accepted")
        self.release()
        expect(other.locator("#toast")).to_contain_text("MB changed this first")
        expect(other.locator("#reply-area")).to_contain_text("passed")

    def test_decisions_from_before_sharing_are_offered_not_uploaded(self):
        key = f"morning-move-{self.plan}"
        p = self.page
        offer = self.current()
        p.evaluate("([k, id]) => { localStorage.removeItem(k + '-shared'); localStorage.setItem(k, JSON.stringify({[id]: {reply: 'YES', approved: true}})); }",
                   [key, offer])
        p.reload()
        p.wait_for_function("sync === true")
        dialog = p.get_by_role("dialog", name="Load saved decisions?")
        expect(dialog).to_contain_text("1 decision")
        self.assertIsNone(self.stored(offer))
        self.button("confirm-load").click()
        self.saved_for_everyone()
        self.assertEqual((self.stored(offer)["reply"], self.stored(offer)["approved"]), ("YES", True))
        expect(p.locator("#toast")).to_contain_text("1 save for everyone")


if __name__ == "__main__":
    unittest.main()
