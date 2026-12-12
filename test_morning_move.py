"""Checks for Morning Move. Run:  python -m unittest -v

They run against the sample exports in data/ for Friday, December 11, 2026.
"""
import copy
import datetime as dt
import os
import shutil
import unittest

import claude_layer
import morning_move as mm

HERE = os.path.dirname(os.path.abspath(__file__))
TODAY = dt.date(2026, 12, 11)


def fresh_plan():
    data = mm.load(os.path.join(HERE, "data"), os.path.join(HERE, "rules", "product_rules.csv"))
    return data, mm.build_plan(data, TODAY)


class PlanChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.plan = fresh_plan()
        cls.place = [p for p in cls.plan["pallets"] if p["group"] == "to_place"]

    def test_every_pallet_is_in_exactly_one_group(self):
        self.assertEqual(len(self.plan["pallets"]), len(self.data["inventory"]))
        groups = {"check_first", "to_place", "promised", "no_date", "nonfood", "later", "label_needed", "tefap"}
        self.assertTrue(all(p["group"] in groups for p in self.plan["pallets"]))

    def test_cases_reconcile_on_every_pallet(self):
        for p in self.place:
            offered = sum(o["cases"] for o in p["offers"])
            self.assertEqual(p["promised"] + offered + p["unplaced"], p["on_hand"], p["pallet_id"])

    def test_past_date_pallets_get_no_offers(self):
        for p in self.plan["pallets"]:
            if p["group"] != "to_place":
                self.assertEqual(p["offers"], [], p["pallet_id"])

    def test_no_offer_to_a_partner_flagged_no(self):
        for p in self.place:
            for o in p["offers"] + p["backups"]:
                flag = self.data["partners"][o["partner_id"]]["can_take_same_day_offer"]
                self.assertNotEqual(flag.strip().lower(), "no")

    def test_no_offer_to_a_mobile_market(self):
        for p in self.place:
            for o in p["offers"] + p["backups"]:
                self.assertNotEqual(self.data["partners"][o["partner_id"]]["type"], "Mobile market host")

    def test_storage_fits(self):
        for p in self.place:
            for o in p["offers"]:
                info = self.data["partners"][o["partner_id"]]
                if p["storage"] == "Refrigerated":
                    self.assertEqual(info["has_cooler"], "yes")
                if p["storage"] == "Frozen":
                    self.assertEqual(info["has_freezer"], "yes")

    def test_distribution_is_in_time_and_not_cancelled(self):
        cancelled = {(c["partner_id"], c["date"]) for c in self.data["calendar"] if c["cancelled"] == "yes"}
        for p in self.place:
            for o in p["offers"]:
                day = o["distribution"]["date"]
                self.assertTrue(TODAY <= day <= p["deadline"], o["offer_id"])
                self.assertNotIn((o["partner_id"], day.isoformat()), cancelled)

    def test_unsplittable_pallets_get_one_whole_offer(self):
        for p in self.place:
            if not p["can_split"] and p["offers"]:
                self.assertEqual(len(p["offers"]), 1)
                self.assertEqual(p["offers"][0]["cases"], p["balance"])

    def test_outputs_never_contain_partner_names(self):
        out = os.path.join(HERE, "outputs_test")
        os.makedirs(out, exist_ok=True)
        mm.write_move_list(self.plan, os.path.join(out, "move_list.csv"))
        mm.write_report(self.plan, os.path.join(out, "morning_report.html"))
        mm.write_desk(self.plan, os.path.join(out, "approval_desk.html"), os.path.join(HERE, "desk_template.html"))
        mm.write_drafts(self.plan, os.path.join(out, "offer_drafts.md"))
        mm.write_decisions(self.plan, os.path.join(out, "decisions.csv"))
        labels = {info["label"] for info in self.data["partners"].values()}
        self.addCleanup(shutil.rmtree, out, True)
        for name in os.listdir(out):
            with open(os.path.join(out, name), encoding="utf-8") as f:
                text = f.read()
            for label in labels:
                self.assertNotIn(label, text, name)
            for word in ("discard", "trash", "expired", "bad food"):
                self.assertNotIn(word, text.lower(), name)

    def test_weekend_gap_is_found(self):
        early = mm.summary(self.plan)["early"]
        self.assertTrue(early)
        for p in early:
            self.assertEqual(p["deadline"], dt.date(2026, 12, 13))      # Sunday
            self.assertEqual(p["last_distribution"], dt.date(2026, 12, 12))  # Saturday


class ReplyLoop(unittest.TestCase):
    def setUp(self):
        _, self.plan = fresh_plan()
        self.pallet = next(p for p in self.plan["pallets"]
                           if p["group"] == "to_place" and p["can_split"] and p["offers"]
                           and p["offers"][0]["cases"] >= 4)
        self.offer = self.pallet["offers"][0]

    def decide(self, reply, approved=""):
        rows = [{"offer_id": self.offer["offer_id"], "reply": reply, "staff_approved": approved}]
        return mm.apply_decisions(self.plan, rows)

    def test_a_pending_offer_never_prints(self):
        pulls, waiting, _, errors = self.decide("")
        self.assertEqual((pulls, waiting, errors), ([], [], []))

    def test_an_accepted_offer_waits_for_staff_approval(self):
        pulls, waiting, _, _ = self.decide("YES")
        self.assertEqual(pulls, [])
        self.assertEqual(len(waiting), 1)

    def test_an_approved_yes_prints_the_full_offer(self):
        pulls, _, _, _ = self.decide("YES", "yes")
        self.assertEqual([o["accepted"] for _, o in pulls], [self.offer["cases"]])

    def test_a_partial_reply_releases_only_the_difference(self):
        before = self.decide("")[2]
        open_before = next((p["remaining"] for p in before if p is self.pallet), 0)
        take = self.offer["cases"] - 3
        pulls, _, still_open, _ = self.decide(f"yes {take}", "yes")
        self.assertEqual(pulls[0][1]["accepted"], take)
        self.assertEqual(self.pallet["remaining"], open_before + 3)
        self.assertIn(self.pallet, still_open)

    def test_a_pass_releases_everything_offered(self):
        before = self.decide("")[2]
        open_before = next((p["remaining"] for p in before if p is self.pallet), 0)
        pulls, _, _, _ = self.decide("PASS", "yes")
        self.assertEqual(pulls, [])
        self.assertEqual(self.pallet["remaining"], open_before + self.offer["cases"])

    def test_a_reply_above_the_offer_is_rejected(self):
        pulls, _, _, errors = self.decide(f"YES {self.offer['cases'] + 1}", "yes")
        self.assertEqual(pulls, [])
        self.assertEqual(len(errors), 1)

    def test_a_garbled_reply_is_rejected(self):
        pulls, _, _, errors = self.decide("sure thing", "yes")
        self.assertEqual(pulls, [])
        self.assertEqual(len(errors), 1)

    def test_an_unsplittable_pallet_rejects_a_partial_yes(self):
        self.pallet["can_split"] = False
        pulls, _, _, errors = self.decide(f"YES {self.offer['cases'] - 1}", "yes")
        self.assertEqual(pulls, [])
        self.assertEqual(len(errors), 1)
        pulls, _, _, errors = self.decide("YES", "yes")
        self.assertEqual(len(pulls), 1)
        self.assertEqual(errors, [])


class Regression(unittest.TestCase):
    """Guards added with the three-queue page: none of it may change who is offered what."""

    def test_the_same_inputs_always_give_the_same_offers(self):
        first = [(o["offer_id"], o["cases"]) for _, o in mm.all_offers(fresh_plan()[1])]
        second = [(o["offer_id"], o["cases"]) for _, o in mm.all_offers(fresh_plan()[1])]
        self.assertEqual(first, second)
        self.assertEqual(mm.plan_fingerprint(fresh_plan()[1]), mm.plan_fingerprint(fresh_plan()[1]))

    def test_reserved_cases_are_never_counted_as_free(self):
        _, plan = fresh_plan()
        place = [p for p in plan["pallets"] if p["group"] == "to_place"]
        mm.apply_decisions(plan, [])  # nobody has answered yet
        for p in place:
            offered = sum(o["cases"] for o in p["offers"])
            self.assertEqual(p["pending"], offered, p["pallet_id"])
            self.assertEqual(p["remaining"], p["unplaced"], p["pallet_id"])
            self.assertEqual((p["accepted_waiting"], p["approved"]), (0, 0))

    def test_free_reserved_waiting_and_approved_always_add_up(self):
        _, plan = fresh_plan()
        place = [p for p in plan["pallets"] if p["group"] == "to_place" and p["can_split"] and len(p["offers"]) >= 2]
        p = next(x for x in place if x["offers"][0]["cases"] >= 4 and x["offers"][1]["cases"] >= 4)
        a, b = p["offers"][0], p["offers"][1]
        rows = [{"offer_id": a["offer_id"], "reply": f"YES {a['cases'] - 2}", "staff_approved": "yes"},
                {"offer_id": b["offer_id"], "reply": f"YES {b['cases'] - 1}", "staff_approved": ""}]
        mm.apply_decisions(plan, rows)
        others = sum(o["cases"] for o in p["offers"][2:])
        self.assertEqual(p["approved"], a["cases"] - 2)
        self.assertEqual(p["accepted_waiting"], b["cases"] - 1)
        self.assertEqual(p["pending"], others)
        self.assertEqual(p["remaining"], p["unplaced"] + 3)
        self.assertEqual(p["promised"] + p["pending"] + p["accepted_waiting"] + p["approved"] + p["remaining"],
                         p["on_hand"])

    def test_a_reply_recorded_against_a_different_plan_is_refused(self):
        _, plan = fresh_plan()
        o = mm.all_offers(plan)[0][1]
        rows = [{"offer_id": o["offer_id"], "cases_offered": str(o["cases"] + 5), "reply": "YES",
                 "staff_approved": "yes"}]
        pulls, _, _, errors = mm.apply_decisions(plan, rows)
        self.assertEqual(pulls, [])
        self.assertEqual(len(errors), 1)

    def test_every_offer_says_why_and_marks_an_additional_trip(self):
        _, plan = fresh_plan()
        for _, o in mm.all_offers(plan):
            texts = [w["text"] for w in o["why"]]
            self.assertGreaterEqual(len(texts), 4, o["offer_id"])
            extra = any(t.startswith("Additional trip required") for t in texts)
            self.assertEqual(extra, o["handoff"].startswith("Needs"), o["offer_id"])
            self.assertTrue(o["caution"])

    def test_every_listed_pallet_shows_where_its_date_came_from(self):
        _, plan = fresh_plan()
        allowed = {"Staff-confirmed mapping", "Proposed mapping", "Export estimate"}
        for p in plan["pallets"]:
            if p["group"] in ("to_place", "check_first"):
                self.assertIn(p["confidence"], allowed, p["pallet_id"])
                self.assertTrue(p["calc"]["rule"])

    def test_the_pull_sheet_lists_only_approved_cases_and_the_checks(self):
        _, plan = fresh_plan()
        offers = [o for _, o in mm.all_offers(plan)]
        rows = [{"offer_id": offers[0]["offer_id"], "reply": "YES", "staff_approved": "yes"},
                {"offer_id": offers[1]["offer_id"], "reply": "YES", "staff_approved": ""}]
        pulls, _, _, _ = mm.apply_decisions(plan, rows)
        out = os.path.join(HERE, "outputs_test")
        os.makedirs(out, exist_ok=True)
        self.addCleanup(shutil.rmtree, out, True)
        path = os.path.join(out, "pull_sheet.html")
        mm.write_pull_sheet(plan, pulls, path)
        with open(path, encoding="utf-8") as f:
            page = f.read()
        self.assertIn("1 approved line,", page)
        self.assertIn(offers[0]["partner_id"], page)
        self.assertEqual(page.count("class='loc'"), 1 + len(mm.holds(plan)))
        self.assertIn("Do not load until checked", page)


class StaffRules(unittest.TestCase):
    """The four answers food bank staff gave on December 12, 2026."""

    @classmethod
    def setUpClass(cls):
        cls.data, cls.plan = fresh_plan()
        cls.rows = {r["pallet_id"]: r for r in cls.data["inventory"]}

    def test_frozen_food_with_no_label_is_never_offered(self):
        frozen = [p for p in self.plan["pallets"] if p["storage"] == "Frozen"]
        unlabeled = [p for p in frozen if not self.rows[p["pallet_id"]]["date_on_label"]]
        self.assertTrue(unlabeled)
        for p in unlabeled:
            self.assertEqual(p["group"], "label_needed", p["pallet_id"])
            self.assertEqual(p["offers"], [])
            self.assertEqual(p["confidence"], "Staff-confirmed mapping")
        for p in frozen:
            if self.rows[p["pallet_id"]]["date_on_label"]:
                self.assertNotEqual(p["group"], "label_needed", p["pallet_id"])

    def test_a_label_date_wins_over_the_pickup_date_except_for_prepared_food(self):
        for p in self.plan["pallets"]:
            if p["item_code"] in ("L4001", "L4005"):
                continue
            if self.rows[p["pallet_id"]]["date_on_label"] and p["deadline"]:
                self.assertTrue(p["basis"].startswith("Label date"), p["pallet_id"])

    def test_prepared_food_gets_three_days_counting_the_prepared_day_as_day_one(self):
        # Staff: a meal prepared 12/11 can still go out 12/13. The pickup date stands in for the
        # prepared date, and the provider's best-by date is not relied on.
        prepared = [p for p in self.plan["pallets"] if p["item_code"] in ("L4001", "L4005")]
        self.assertTrue(prepared)
        self.assertTrue(any(self.rows[p["pallet_id"]]["date_on_label"] for p in prepared))
        for p in prepared:
            pickup = dt.date.fromisoformat(self.rows[p["pallet_id"]]["donation_date_on_record"])
            self.assertEqual(p["deadline"], pickup + dt.timedelta(days=2), p["pallet_id"])
            self.assertEqual(p["confidence"], "Staff-confirmed mapping")
            self.assertTrue(any("prepared date is not on the export" in f for f in p["flags"]))

    def test_the_staff_example_meal_from_the_11th_goes_out_through_the_13th(self):
        rule = self.data["rules"]["L4001"]
        pallet = {"date_on_label": "2026-12-11", "donation_date_on_record": "2026-12-11",
                  "received_date": "2026-12-11", "source": "Retail rescue", "est_days_left": ""}
        calc = mm.date_calc(pallet, rule, dt.date(2026, 12, 11))
        self.assertEqual(calc["deadline"], dt.date(2026, 12, 13))

    def test_unfrozen_bread_gets_no_extra_days_but_shows_the_freeze_option(self):
        bread = [p for p in self.plan["pallets"] if p["item_code"] in ("B3001", "B3005", "B3010")]
        for p in bread:
            label = self.rows[p["pallet_id"]]["date_on_label"]
            if label:
                self.assertEqual(p["deadline"], dt.date.fromisoformat(label), p["pallet_id"])
            if p["group"] == "to_place":
                self.assertTrue(any("freeze" in f for f in p["flags"]), p["pallet_id"])

    def test_mixed_pallets_say_the_date_on_each_box_decides(self):
        mixed = [p for p in self.plan["pallets"] if p["item_code"] in ("M3000", "M5500", "U9900", "G7060", "G7061")]
        self.assertTrue(mixed)
        for p in mixed:
            self.assertTrue(any(f.startswith("Mixed pallet") for f in p["flags"]), p["pallet_id"])

    def test_the_pull_sheet_names_unlabeled_frozen_pallets_on_orders(self):
        rows = mm.label_rows(self.plan)
        self.assertTrue(rows)
        page = mm.sheet_html("Fri Dec 11", [], mm.hold_rows(self.plan), "now", rows)
        for r in rows:
            self.assertIn(r["loc"], page)
        self.assertIn("cannot be passed out", page)


class MissingExports(unittest.TestCase):
    def test_a_missing_export_is_named_in_plain_words(self):
        folder = os.path.join(HERE, "outputs_test", "partial")
        os.makedirs(folder, exist_ok=True)
        self.addCleanup(shutil.rmtree, os.path.join(HERE, "outputs_test"), True)
        for name in mm.EXPORTS:
            if name != "p3_orders.csv":
                shutil.copy(os.path.join(HERE, "data", name), folder)
        with self.assertRaises(SystemExit) as stop:
            mm.load(folder, os.path.join(HERE, "rules", "product_rules.csv"))
        message = str(stop.exception)
        self.assertIn("p3_orders.csv: the Primarius orders", message)
        self.assertNotIn("p3_order_lines.csv", message)
        self.assertNotIn("Traceback", message)


class OfferSafeguards(unittest.TestCase):
    """TEFAP food stays with staff, and every message carries what a partner needs to know."""

    @classmethod
    def setUpClass(cls):
        cls.data, cls.plan = fresh_plan()
        cls.rows = {r["pallet_id"]: r for r in cls.data["inventory"]}
        cls.groups = mm.draft_groups(cls.plan)
        cls.drafts = {pid: mm.draft_text(pid, lines, TODAY) for pid, lines in cls.groups.items()}

    def test_tefap_food_is_listed_for_staff_and_never_offered(self):
        self.assertEqual([p["pallet_id"] for p in self.plan["pallets"] if p["group"] == "tefap"], ["PID487585"])
        for p in self.plan["pallets"]:
            if mm.is_tefap(self.rows[p["pallet_id"]]):
                self.assertEqual((p["offers"], p["backups"]), ([], []), p["pallet_id"])

    def test_every_draft_says_when_to_answer(self):
        for text in self.drafts.values():
            self.assertEqual(text.count("Please answer "), 1)
        early = [pid for pid, lines in self.groups.items()
                 if any(o["trip_time"] and o["trip_time"] <= mm.REPLY_BY for _, o in lines)]
        self.assertIn("P-009", early)
        for pid, text in self.drafts.items():
            self.assertEqual("when today's trip starts" in text, pid in early, pid)

    def test_a_passed_printed_date_is_told_to_the_partner(self):
        p, o = next(x for x in mm.all_offers(self.plan))
        old = dict(p, in_grace=True, printed=dt.date(2026, 12, 1))
        self.assertIn("The printed date, Tue Dec 1, has passed.", mm.draft_text("P-001", [(old, o)], TODAY))
        self.assertNotIn("has passed", mm.draft_text("P-001", [(dict(p, in_grace=False), o)], TODAY))

    def test_a_reworded_draft_must_keep_the_reply_time(self):
        text = self.drafts["P-009"]
        changed = text.replace("Please answer ", "Kindly note: ")
        fake = lambda system, payload, schema: {
            "drafts": [{"partner_id": "P-009", "english": changed, "spanish": ""}]}
        self.assertEqual(claude_layer.phrase_drafts({"P-009": text}, set(), ask=fake)["P-009"], text)


class MessyExports(unittest.TestCase):
    """Files opened and saved in Excel plan the same way, and anything unreadable is said out loud."""

    @classmethod
    def setUpClass(cls):
        cls.data, plan = fresh_plan()
        cls.good = cls.offers(plan)
        cls.clean = plan

    @staticmethod
    def offers(plan):
        return [(o["offer_id"], o["cases"], o["handoff"], o["distribution"]["date"], o["distribution"]["start"])
                for _, o in mm.all_offers(plan)]

    def messy(self, change, today=TODAY):
        data = copy.deepcopy(self.data)
        change(data)
        return mm.build_plan(data, today)

    def test_the_sample_files_raise_no_warnings(self):
        self.assertEqual(self.clean["warnings"], [])

    def test_excel_dates_and_times_give_the_same_plan(self):
        def excel(value):
            d = mm.to_date(value)
            if d:
                return f"{d.month}/{d.day}/{d.year}"
            return value[1:] if len(value) == 5 and value[2] == ":" and value[0] == "0" else value

        def change(data):
            for name in ("inventory", "calendar", "delivery", "orders"):
                for r in data[name]:
                    r.update({k: excel(v) for k, v in r.items()})
        plan = self.messy(change)
        self.assertEqual(self.offers(plan), self.good)
        self.assertEqual(len(plan["warnings"]), 1)
        self.assertIn("month/day/year", plan["warnings"][0])

    def test_yes_no_capitals_and_commas_give_the_same_plan(self):
        def change(data):
            for r in data["partners"].values():
                r["has_cooler"], r["has_freezer"] = r["has_cooler"].upper(), r["has_freezer"].title()
                r["can_take_same_day_offer"] = r["can_take_same_day_offer"].title()
            for r in data["calendar"]:
                r["cancelled"] = r["cancelled"].title()
            for r in data["inventory"]:
                r["lbs"] = f"{int(r['lbs']):,}"
                r["storage"] = r["storage"].lower()
        plan = self.messy(change)
        self.assertEqual(self.offers(plan), self.good)
        self.assertEqual(plan["warnings"], [])
        self.assertEqual(mm.tidy_number("1,200"), "1200")

    def test_a_repeated_pallet_is_counted_once(self):
        plan = self.messy(lambda data: data["inventory"].extend(copy.deepcopy(data["inventory"])))
        self.assertEqual(self.offers(plan), self.good)
        self.assertIn("counted once", " ".join(plan["warnings"]))

    def test_a_pallet_repeated_with_different_details_is_held(self):
        pid = self.good[0][0].rsplit("-P-", 1)[0]

        def change(data):
            row = next(r for r in data["inventory"] if r["pallet_id"] == pid)
            data["inventory"].append(dict(row, cases_on_hand="99"))
        self.held(self.messy(change), pid)

    def test_a_value_that_cannot_be_read_holds_the_pallet(self):
        pid = self.good[0][0].rsplit("-P-", 1)[0]
        for column, value in (("date_on_label", "31/12/2026"), ("date_on_label", "soon"), ("cases_on_hand", ""),
                              ("cases_on_hand", "lots"), ("cases_on_open_orders", "?"), ("storage", "Shed")):
            with self.subTest(column=column, value=value):
                self.held(self.messy(lambda data: next(
                    r for r in data["inventory"] if r["pallet_id"] == pid).update({column: value})), pid)

    def held(self, plan, pid):
        rows = [p for p in plan["pallets"] if p["pallet_id"] == pid]
        self.assertEqual([(p["group"], p["offers"]) for p in rows], [("no_date", [])])
        self.assertIn(pid, " ".join(plan["warnings"]))

    def test_the_wrong_day_is_pointed_out(self):
        for day, words in ((dt.date(2026, 12, 12), "The newest are for Fri Dec 11"),
                           (dt.date(2026, 12, 10), "food received Fri Dec 11"),
                           (dt.date(2027, 3, 1), "no offers can be made")):
            self.assertIn(words, " ".join(self.messy(lambda data: None, day)["warnings"]))

    def test_the_exports_passed_in_are_not_changed(self):
        before = copy.deepcopy(self.data)
        mm.build_plan(self.data, TODAY)
        self.assertEqual(self.data, before)


class ClaudeLayerGuards(unittest.TestCase):
    """The Claude step is tested with a stand-in reply, so no key or network is needed."""

    TEMPLATE = ("## P-040\n\nHandoff: Add to today's dock pickup, order SO900596 (08:30)\n\n"
                "Subject: Same-day food offer for Fri Dec 11\n\nHello.\n\n"
                "1. DELI MEALS ASST: 19 cases, about 370 lb, refrigerated. Best handed out by Fri Dec 11.\n\n"
                "Please reply with one line per item:\n  1 YES 19 (or a smaller number)   or   1 PASS\n")

    def reply(self, english, spanish=""):
        return lambda system, payload, schema: {
            "drafts": [{"partner_id": "P-040", "english": english, "spanish": spanish}]}

    def test_a_reworded_draft_with_the_same_numbers_is_kept(self):
        better = self.TEMPLATE.replace("Hello.", "Good morning, and thank you for all you do.")
        out = claude_layer.phrase_drafts({"P-040": self.TEMPLATE}, set(), ask=self.reply(better))
        self.assertIn("Good morning", out["P-040"])

    def test_a_draft_with_a_changed_quantity_falls_back_to_the_template(self):
        wrong = self.TEMPLATE.replace("19 cases", "29 cases")
        out = claude_layer.phrase_drafts({"P-040": self.TEMPLATE}, set(), ask=self.reply(wrong))
        self.assertEqual(out["P-040"], self.TEMPLATE)

    def test_a_draft_that_drops_a_reply_line_falls_back(self):
        gone = self.TEMPLATE.replace("  1 YES 19 (or a smaller number)   or   1 PASS", "Reply 1 YES 19 or 1 PASS")
        out = claude_layer.phrase_drafts({"P-040": self.TEMPLATE}, set(), ask=self.reply(gone))
        self.assertEqual(out["P-040"], self.TEMPLATE)

    def test_spanish_is_added_only_when_wanted_and_numbers_match(self):
        spanish = self.TEMPLATE.replace("Hello.", "Hola.")
        out = claude_layer.phrase_drafts({"P-040": self.TEMPLATE}, {"P-040"}, ask=self.reply(self.TEMPLATE, spanish))
        self.assertIn("Español", out["P-040"])
        out = claude_layer.phrase_drafts({"P-040": self.TEMPLATE}, set(), ask=self.reply(self.TEMPLATE, spanish))
        self.assertNotIn("Español", out["P-040"])
        bad = spanish.replace("19 cases", "91 cases")
        out = claude_layer.phrase_drafts({"P-040": self.TEMPLATE}, {"P-040"}, ask=self.reply(self.TEMPLATE, bad))
        self.assertNotIn("Español", out["P-040"])

    def test_a_comment_note_with_an_invented_number_is_dropped(self):
        requests = [{"order_no": "SO1", "comment": "Leche 6 galones"}, {"order_no": "SO2", "comment": "Add bread"}]
        fake = lambda system, payload, schema: {"readings": [
            {"order_no": "SO1", "language": "Spanish", "plain_english": "Asks for 6 gallons of milk.", "restriction": ""},
            {"order_no": "SO2", "language": "English", "plain_english": "Asks for 12 cases of bread.", "restriction": ""}]}
        notes = claude_layer.read_comments(requests, ask=fake)
        self.assertIn("6 gallons", notes["SO1"])
        self.assertNotIn("SO2", notes)

    def test_the_plan_still_runs_when_claude_is_unavailable(self):
        out = os.path.join(HERE, "outputs_test")
        self.addCleanup(shutil.rmtree, out, True)
        saved = os.environ.pop("ANTHROPIC_API_KEY", None)
        saved_token = os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
        try:
            code = mm.main(["plan", "--today", "2026-12-11", "--out", out, "--use-claude"])
        finally:
            for key, value in (("ANTHROPIC_API_KEY", saved), ("ANTHROPIC_AUTH_TOKEN", saved_token)):
                if value is not None:
                    os.environ[key] = value
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(os.path.join(out, "offer_drafts.md")))


if __name__ == "__main__":
    unittest.main()
