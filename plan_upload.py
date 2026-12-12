"""Build a morning plan from exports uploaded through the page.

Used by both servers (ask_claude.py on your own computer, api/app.py on the hosted site).
The files are written to a temporary folder, the same planning code runs on them, and the
folder is deleted. Nothing uploaded is kept, and nothing is written to any food bank system.

The page removes every column this tool does not read (partner names, for one) before it
uploads, so only the columns listed in EXPORTS leave the computer.
"""
import datetime as dt
import json
import os
import tempfile

import ask_claude
import morning_move as mm

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_UPLOAD = 4_000_000  # bytes of JSON accepted in one upload

# kind: (file name the planner expects, what staff call it, required columns, optional columns)
EXPORTS = {
    "inventory": ("p1_inventory_on_hand.csv", "Primarius inventory on hand",
                  ["pallet_id", "item_code", "item_description", "category", "storage", "source",
                   "received_date", "donation_date_on_record", "sorted_on", "date_on_label",
                   "cases_on_hand", "lbs", "location", "posted_to_portal", "cases_on_open_orders"],
                  ["est_days_left"]),
    "partners": ("shared_partners.csv", "Airtable partner list",
                 ["partner_id", "type", "gets_food_by", "has_cooler", "has_freezer",
                  "dry_storage_pallets", "can_take_same_day_offer"],
                 ["cold_storage_pallets"]),
    "calendar": ("shared_distribution_calendar.csv", "Airtable distribution schedule",
                 ["date", "partner_id", "distribution_type", "start_time", "expected_households",
                  "cancelled"],
                 ["food_drop_time", "pallets_planned"]),
    "delivery": ("p3_delivery_sheets.csv", "Delivery sheets for the day",
                 ["date", "stop_type", "who", "order_no", "window_given"], []),
    "orders": ("p3_orders.csv", "Primarius orders",
               ["order_no", "partner_id", "requested_date", "delivery_or_pickup",
                "time_partner_chose", "status", "comment_box"], []),
    "order_lines": ("p3_order_lines.csv", "Primarius order lines",
                    ["order_no", "line_result"], []),
}


class UploadError(ValueError):
    """A problem with the uploaded files, worded for the person who uploaded them."""


def header_of(text):
    first = text.lstrip("﻿").splitlines()[0] if text.strip() else ""
    return [h.strip().strip('"') for h in first.split(",")]


def check_files(files):
    if not isinstance(files, dict):
        raise UploadError("No files arrived. Choose the six export files and try again.")
    problems = []
    for kind, (_, name, required, _) in EXPORTS.items():
        text = files.get(kind)
        if not isinstance(text, str) or not text.strip():
            problems.append(f"{name}: the file is missing.")
            continue
        missing = [c for c in required if c not in header_of(text)]
        if missing:
            problems.append(f"{name}: missing column{'s' if len(missing) > 1 else ''} {', '.join(missing)}.")
        elif len(text.strip().splitlines()) < 2:
            problems.append(f"{name}: the file has a header but no rows.")
    if problems:
        raise UploadError("These exports can't be used yet. " + " ".join(problems))


def build_plan_from_uploads(files, today, rules_path=None):
    """Return the plan (the same data the approval page shows) for the uploaded exports."""
    if not isinstance(today, dt.date):
        today = mm.to_date(today if isinstance(today, str) else "")
    if not today:
        raise UploadError("Choose the date of the inventory export.")
    check_files(files)
    rules_path = rules_path or os.path.join(HERE, "rules", "product_rules.csv")
    with tempfile.TemporaryDirectory() as folder:
        for kind, (filename, *_rest) in EXPORTS.items():
            with open(os.path.join(folder, filename), "w", encoding="utf-8", newline="") as f:
                f.write(files[kind].lstrip("﻿"))
        try:
            plan = mm.build_plan(mm.load(folder, rules_path), today)
            page = os.path.join(folder, "approval_desk.html")
            mm.write_desk(plan, page, os.path.join(HERE, "desk_template.html"))
            with open(page, encoding="utf-8") as f:
                return json.loads(ask_claude.plan_context(f.read()))
        except UploadError:
            raise
        except KeyError as e:
            raise UploadError(f"One of the exports is missing the column {e}. Check the files and try again.")
        except (ValueError, AssertionError, SystemExit) as e:
            raise UploadError("The exports could not be read as a plan. A date or a number may be in an "
                              f"unexpected form. Detail: {str(e)[:200] or type(e).__name__}")


def handle_upload(raw_body):
    """(status, content type, text) for a POST /plan body. Shared by both servers."""
    try:
        body = json.loads(raw_body)
        plan = build_plan_from_uploads(body.get("files"), body.get("today"))
    except UploadError as e:
        return 400, "text/plain", str(e)
    except (ValueError, AttributeError):
        return 400, "text/plain", "The upload could not be read. Reload the page and try again."
    return 200, "application/json", json.dumps({"plan": plan}, ensure_ascii=False, separators=(",", ":"))


def plan_text_from(body, fallback):
    """The plan Claude should answer from: the one the page is showing, if it sent one."""
    plan = body.get("plan") if isinstance(body, dict) else None
    if isinstance(plan, dict) and isinstance(plan.get("pallets"), list) and plan.get("iso"):
        return json.dumps(plan, ensure_ascii=False, separators=(",", ":"))
    return fallback
