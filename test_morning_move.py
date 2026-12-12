"""Checks for Morning Move. Run:  python -m unittest -v

They run against the sample exports in data/ for Friday, December 11, 2026.
"""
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
        groups = {"check_first", "to_place", "promised", "no_date", "nonfood", "later"}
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
