#!/usr/bin/env python3
"""Morning Move: which short-life pallets must move today, and who could take them.

Reads six exports and one rules table. Writes lists and drafts for staff to review.
It never sends anything and never writes to Primarius or any other system.

    python morning_move.py plan  --today 2026-12-11   # ranked list, offers, drafts
    python morning_move.py sheet --today 2026-12-11   # pull sheet from staff decisions

Standard library only. Works on record IDs; partner names are never read.
"""
import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
from collections import defaultdict

HORIZON_DAYS = 3            # "short-life" means this many days or fewer
ASK_LBS_PER_HOUSEHOLD = 25  # spreading setting, NOT a food bank cap. 0 turns it off.
MAX_OFFERS_PER_PALLET = 3   # first-choice partners per pallet
MIN_OFFER_CASES = 5         # don't draft an offer smaller than this
EARLY_DISTRIBUTION = "10:00"  # a same-day distribution starting by this time is tight
REPLY_BY = "08:30"          # default time partners are asked to answer by. Our guess: confirm with staff.
FLAG_ORDER = {"yes": 0, "call first": 1, "": 2}
ZONE_ORDER = {"DOCK": 0, "C": 1, "D": 2, "F": 3}
STORAGE_NEEDS = {"Dry": "dry storage", "Refrigerated": "a cooler", "Frozen": "a freezer"}
# Words partners type in the comment box, and the pallets that would answer them.
REQUEST_WORDS = {
    "bread": (r"\b(bread|pan)\b", lambda p: "BREAD" in p["item"]),
    "milk": (r"\b(milk|leche)\b", lambda p: "MILK" in p["item"]),
    "produce": (r"\b(produce|fruit|fruta|verduras?|vegetables?)\b", lambda p: p["category"] == "Produce"),
}


# ---------------------------------------------------------------- helpers
def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def to_date(text):
    try:
        return dt.date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def to_num(text, default=0.0):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def nice(d):
    return d.strftime("%a %b %d").replace(" 0", " ") if d else ""


def clock(t):
    """'08:30' as '8:30 AM'."""
    h, m = int(t[:2]), t[3:5]
    return f"{h % 12 or 12}:{m} {'AM' if h < 12 else 'PM'}"


def is_tefap(row):
    """USDA (TEFAP) food has its own partner rules, and the exports do not say who is approved."""
    return bool(re.search(r"tefap|usda", f"{row.get('source', '')} {row.get('item_description', '')}", re.I))


def zone_key(location):
    zone = "DOCK" if location.upper().startswith("DOCK") else location[:1].upper()
    return (ZONE_ORDER.get(zone, 9), location)


# ---------------------------------------------------------------- loading
EXPORTS = {
    "p1_inventory_on_hand.csv": "the Primarius inventory on hand",
    "shared_partners.csv": "the Airtable partner list",
    "shared_distribution_calendar.csv": "the Airtable distribution schedule",
    "p3_delivery_sheets.csv": "the day's delivery sheets",
    "p3_orders.csv": "the Primarius orders",
    "p3_order_lines.csv": "the Primarius order lines",
}


def load(data_dir, rules_path):
    j = lambda name: os.path.join(data_dir, name)
    missing = [f"  - {name}: {what}" for name, what in EXPORTS.items() if not os.path.isfile(j(name))]
    if missing:
        sys.exit(f"Morning Move can't start. These export files are missing from {data_dir}:\n"
                 + "\n".join(missing) + "\nExport them and run the plan again.")
    if not os.path.isfile(rules_path):
        sys.exit(f"Morning Move can't start. The rules table is missing: {rules_path}")
    rules = {r["item_code"]: r for r in read_csv(rules_path)}
    return {
        "inventory": read_csv(j("p1_inventory_on_hand.csv")),
        "partners": {r["partner_id"]: r for r in read_csv(j("shared_partners.csv"))},
        "calendar": read_csv(j("shared_distribution_calendar.csv")),
        "delivery": read_csv(j("p3_delivery_sheets.csv")),
        "orders": read_csv(j("p3_orders.csv")),
        "order_lines": read_csv(j("p3_order_lines.csv")),
        "rules": rules,
    }


# ---------------------------------------------------------------- tidying the exports
# Opening an export in Excel and saving it rewrites dates, times and big numbers. Read the usual
# forms, and tell staff about anything that can't be read. A pallet with a value that can't be read
# is kept out of offers, never guessed at.
YES_WORDS = {"yes", "y", "true", "checked", "1"}
NO_WORDS = {"no", "n", "false", "unchecked", "0"}
BLANK_WORDS = {"", "n/a", "na", "none", "null", "-"}
SLASH_DATE = r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?:\s+\d.*)?"


def tidy_date(text):
    """ISO text, '' for blank, or None when it can't be read. 12/11/2026 is month/day/year."""
    t = (text or "").strip()
    if t.lower() in BLANK_WORDS:
        return ""
    iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ]\d.*)?", t)
    slash = re.fullmatch(SLASH_DATE, t)
    try:
        if iso:
            return dt.date(*map(int, iso.groups())).isoformat()
        if slash:
            m, d, y = map(int, slash.groups())
            return dt.date(y + 2000 if y < 100 else y, m, d).isoformat()
    except ValueError:
        pass
    return None


def tidy_number(text):
    """Plain digits, '' for blank, or None when it can't be read. '1,200' becomes '1200'."""
    t = (text or "").strip()
    if t.lower() in BLANK_WORDS:
        return ""
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", t):
        t = t.replace(",", "")
    return t if re.fullmatch(r"-?\d+(\.\d+)?", t) else None


def tidy_times(text):
    """'8:30', '08:30:00' and '8:30 AM' all become '08:30'. Other words are left alone."""
    def one(m):
        h, half = int(m[1]), (m[3] or "").upper()
        h = h % 12 + (12 if half == "PM" else 0) if half else h
        return f"{h:02d}:{m[2]}"
    return re.sub(r"\b(\d{1,2}):(\d\d)(?::\d\d)?(?:\s*([AaPp][Mm])\b)?", one, text or "")


def tidy(data, today, horizon):
    """Return (a cleaned copy of the exports, plain-language warnings for staff)."""
    warnings, slashes = [], []
    some = lambda items: ", ".join(items[:6]) + (f" and {len(items) - 6} more" if len(items) > 6 else "")
    rows_of = lambda rows: [{k: "" if v is None else v for k, v in r.items()} for r in rows
                            if any(isinstance(v, str) and v.strip() for v in r.values())]
    out = dict(data, **{k: rows_of(data[k]) for k in
                        ("inventory", "calendar", "delivery", "orders", "order_lines")})
    out["partners"] = {pid: {k: "" if v is None else v for k, v in r.items()}
                       for pid, r in data["partners"].items() if (pid or "").strip()}

    def dates(rows, columns, file):
        """Rewrite the dates in place. Returns (row, column, original) for each one that can't be read."""
        bad = []
        for r in rows:
            for c in columns:
                raw, value = r.get(c, ""), tidy_date(r.get(c, ""))
                if value is None:
                    bad.append((r, c, raw))
                elif file not in slashes and re.fullmatch(SLASH_DATE, raw.strip()):
                    slashes.append(file)
                r[c] = value or ""
        return bad

    # Inventory. A value that can't be read holds that pallet for staff.
    held = defaultdict(list)

    def hold(r, why):
        held[why].append(r.get("pallet_id") or "a row with no pallet ID")
        r["_hold"] = f"Held for staff: {why}"

    inventory = out["inventory"]
    for r, c, raw in dates(inventory, ("received_date", "donation_date_on_record", "sorted_on",
                                       "date_on_label"), "inventory"):
        hold(r, f"a date on the export can't be read ('{raw.strip()}')")
    for r in inventory:
        r["storage"] = r["storage"].strip().capitalize()
        if r["storage"] not in STORAGE_NEEDS:
            hold(r, "the storage type is not Dry, Refrigerated or Frozen")
        for c in ("cases_on_hand", "cases_on_open_orders", "lbs", "est_days_left"):
            value = tidy_number(r.get(c, ""))
            needed = c == "cases_on_hand"
            if value is None or (needed and not value) or (c != "est_days_left" and value.startswith("-")):
                hold(r, f"{c} is blank or can't be read as a count")
                value = "0" if c != "est_days_left" else ""
            r[c] = value
    kept, repeats, differ = {}, [], []
    for i, r in enumerate(inventory):
        pid = r["pallet_id"] = r["pallet_id"].strip()
        first = kept.setdefault(pid or i, r)
        if not pid:
            hold(r, "no pallet ID")
        elif first is not r:
            same = {k: v for k, v in first.items() if k != "_hold"} == {k: v for k, v in r.items() if k != "_hold"}
            (repeats if same else differ).append(pid)
            if not same:
                first["_hold"] = "Held for staff: listed more than once with different details"
    out["inventory"] = list(kept.values())
    for why, ids in held.items():
        ids = list(dict.fromkeys(ids))
        warnings.append(f"Kept out of offers because {why}: {some(ids)}. Check by hand before offering or loading.")
    if repeats:
        ids = sorted(set(repeats))
        warnings.append(f"Listed more than once in the inventory and counted once: {some(ids)}.")
    if differ:
        ids = sorted(set(differ))
        warnings.append(f"Kept out of offers because the inventory lists them more than once with different "
                        f"details: {some(ids)}. Check by hand before offering or loading.")

    # The other exports. A row whose date can't be read is left out, and staff are told.
    for key, column, file in (("calendar", "date", "distribution schedule"),
                              ("delivery", "date", "delivery sheets"),
                              ("orders", "requested_date", "orders")):
        bad = dates(out[key], (column,), file)
        if bad:
            warnings.append(f"{len(bad)} row{'s' if len(bad) > 1 else ''} in the {file} left out: the date "
                            f"can't be read ('{bad[0][2].strip()}').")
    if slashes:
        warnings.append(f"Dates written like 12/11/2026 were read as month/day/year in: {', '.join(slashes)}.")

    def yes_no(rows, column, file, unknown):
        odd = []
        for r in rows:
            t = r.get(column, "").strip().lower()
            if t and t not in YES_WORDS | NO_WORDS:
                odd.append(r[column].strip())
            r[column] = "yes" if t in YES_WORDS else "no" if t in NO_WORDS else unknown if t else ""
        if odd:
            warnings.append(f"{column} in the {file} should be yes or no. '{odd[0]}' was read as {unknown}.")

    yes_no(out["partners"].values(), "has_cooler", "partner list", "no")
    yes_no(out["partners"].values(), "has_freezer", "partner list", "no")
    yes_no(out["calendar"], "cancelled", "distribution schedule", "yes")
    for r in out["partners"].values():
        flag = r.get("can_take_same_day_offer", "").strip().lower()
        r["can_take_same_day_offer"] = "yes" if flag in YES_WORDS else "no" if flag in NO_WORDS else flag
    for rows, column, file in ((out["partners"].values(), "dry_storage_pallets", "partner list"),
                               (out["calendar"], "expected_households", "distribution schedule")):
        bad = 0
        for r in rows:
            value = tidy_number(r.get(column, ""))
            bad += value is None
            r[column] = value or ""
        if bad:
            warnings.append(f"{column} in the {file} can't be read as a number on {bad} "
                            f"row{'s' if bad > 1 else ''}, so it was read as 0.")
    for key, columns in (("calendar", ("start_time", "food_drop_time")), ("orders", ("time_partner_chose",)),
                         ("delivery", ("window_given",))):
        for r in out[key]:
            for c in columns:
                r[c] = tidy_times(r.get(c, ""))

    # Is this the right day for these files?
    received = [d for d in (to_date(r["received_date"]) for r in out["inventory"]) if d]
    if received and max(received) > today:
        warnings.append(f"This plan is for {nice(today)}, but the inventory has food received {nice(max(received))}. "
                        "Check the plan date.")
    stops = [d for d in (to_date(r["date"]) for r in out["delivery"]) if d]
    if today not in stops:
        warnings.append(f"The delivery sheets have no stops for {nice(today)}"
                        + (f". The newest are for {nice(max(stops))}" if stops else "") + ". Check the plan date.")
    last = today + dt.timedelta(days=horizon)
    if not any(today <= d <= last for d in (to_date(r["date"]) for r in out["calendar"]) if d):
        warnings.append(f"The distribution schedule has nothing from {nice(today)} to {nice(last)}, so no offers "
                        "can be made. Check the plan date and that file.")
    return out, warnings


# ---------------------------------------------------------------- dates
def date_calc(pallet, rule, today):
    """Work out the last good day and how it was reached. Staff make the food safety call."""
    rule = rule or {}
    label = to_date(pallet.get("date_on_label"))
    pickup = to_date(pallet.get("donation_date_on_record")) or to_date(pallet.get("received_date"))
    calc = {"deadline": None, "basis": "No date on record", "source": "none", "rule": "",
            "label": label, "pickup": pickup, "confidence": "No date on record"}
    if rule.get("label_guide_line") == "NON-FOOD":
        calc.update(basis="Non-food: no date needed", source="nonfood", confidence="")
        return calc
    if rule.get("needs_label") == "yes" and not label:
        line = "Staff: frozen food with no label cannot be passed out"
        calc.update(source="needs_label", rule=line, confidence="Staff-confirmed mapping",
                    basis="No label date on record. " + line)
        return calc
    grace = rule.get("label_grace_days", "")
    window = rule.get("pickup_window_days", "")
    if rule.get("pickup_rule_wins") == "yes" and window != "" and pickup:
        # Prepared food: staff count from the prepared date and do not rely on the provider's
        # best-by date. The export has no prepared date, so the pickup date stands in.
        confirmed = rule.get("date_rule_confirmed", "") == "yes"
        calc.update(deadline=pickup + dt.timedelta(days=int(window)), source="prepared",
                    basis=f"Store pickup {pickup}, used as the prepared date. {rule['pickup_guide_line']}",
                    rule=rule["pickup_guide_line"],
                    confidence="Staff-confirmed mapping" if confirmed else "Proposed mapping")
        return calc
    options = []  # otherwise a label date always wins over the pickup date (staff)
    if label:
        if grace not in ("", "0"):
            options.append((label + dt.timedelta(days=int(grace)),
                            f"Label date {label} plus MCFB grace period ({rule['label_guide_line']})",
                            "label", rule["label_guide_line"]))
        else:
            options.append((label, f"Label date {label}, no grace period in the MCFB guide", "label",
                            rule.get("label_guide_line") or "No guide line mapped: label date used as printed"))
    if pallet.get("source") == "Retail rescue" and window != "" and pickup and not label:
        options.append((pickup + dt.timedelta(days=int(window)),
                        f"Store pickup {pickup}. {rule['pickup_guide_line']}",
                        "pickup", rule["pickup_guide_line"]))
    if options:
        deadline, basis, source, line = min(options)
        confirmed = rule.get("date_rule_confirmed", "") == "yes"
        calc.update(deadline=deadline, basis=basis, source=source, rule=line,
                    confidence="Staff-confirmed mapping" if confirmed else "Proposed mapping")
        return calc
    est = (pallet.get("est_days_left") or "").strip()
    if est not in ("", "n/a"):
        calc.update(deadline=today + dt.timedelta(days=int(float(est))), source="estimate",
                    basis="Estimate on the export (not an MCFB rule)", confidence="Export estimate",
                    rule="No guide rule applies: the estimate on the export is used")
    return calc


def deadline_for(pallet, rule, today):
    """Return (last good day, plain-language basis)."""
    calc = date_calc(pallet, rule, today)
    return calc["deadline"], calc["basis"]


def why_lines(pallet, e):
    """Why this partner is suggested, as (mark, text). mark is ok, warn or unknown."""
    lines = [("ok", f"Has {STORAGE_NEEDS[pallet['storage']]} on record")]
    if e["flag"] == "yes":
        lines.append(("ok", "Says yes to same-day offers"))
    elif e["flag"] == "call first":
        lines.append(("warn", "Asks for a call before any same-day offer"))
    else:
        lines.append(("unknown", "Same-day ability is not on record"))
    if e["trip_kind"] == "extra_pickup":
        lines.append(("warn", "Additional trip required: no dock pickup on file in time"))
    elif e["trip_kind"] == "extra_delivery":
        lines.append(("warn", "Additional trip required: no delivery stop on file in time"))
    else:
        lines.append(("ok", e["trip_why"]))
        if e["early"]:
            lines.append(("warn", "Early driver window: the truck may already be loaded"))
    d = e["dist"]
    if d["date"] == pallet["_today"] and d["start"] and d["start"] <= EARLY_DISTRIBUTION:
        lines.append(("warn", f"Distributes today at {d['start']}: little time to collect"))
    else:
        lines.append(("ok", f"Distributes {nice(d['date'])} at {d['start']}"))
    caution = ("A trip on file does not show there is still time or room to add food. "
               "Confirm both before offering." if e["extra_trip"] == 0 else
               "Confirm they can collect in time, and have room, before offering.")
    return [{"mark": m, "text": t} for m, t in lines], caution


# ---------------------------------------------------------------- planning
def build_plan(data, today, horizon=HORIZON_DAYS, ask=ASK_LBS_PER_HOUSEHOLD, reply_by=REPLY_BY):
    data, warnings = tidy(data, today, horizon)
    partners, rules = data["partners"], data["rules"]

    # Uncancelled distributions from today on, per partner.
    dists = defaultdict(list)
    for c in data["calendar"]:
        d = to_date(c["date"])
        if d and d >= today and c.get("cancelled", "").strip().lower() != "yes":
            dists[c["partner_id"]].append({
                "date": d, "start": c.get("start_time", ""), "type": c.get("distribution_type", ""),
                "households": int(to_num(c.get("expected_households"))),
                "drop": c.get("food_drop_time", ""), "pallets_planned": c.get("pallets_planned", ""),
            })
    for p in dists:
        dists[p].sort(key=lambda x: (x["date"], x["start"]))
    network_days = sorted({x["date"] for p, lst in dists.items() for x in lst
                           if partners.get(p, {}).get("type") != "Mobile market host"})

    # Trips that already exist: today's dock pickups and delivery stops, later open orders.
    trips = defaultdict(list)
    for o in data["orders"]:
        r = to_date(o["requested_date"])
        if not r:
            continue
        kind = o["delivery_or_pickup"]
        if r == today and kind == "Pickup":
            trips[o["partner_id"]].append({"date": r, "order": o["order_no"], "rank": 0,
                "kind": "pickup_today", "early": False, "time": o["time_partner_chose"],
                "short": f"Dock pickup {o['order_no']}, {o['time_partner_chose']}",
                "why": f"Dock pickup requested today at {o['time_partner_chose']} (order {o['order_no']})",
                "text": f"Add to today's dock pickup, order {o['order_no']} ({o['time_partner_chose']})"})
        elif r > today and o["status"] in ("Entered", "Reviewed"):
            trips[o["partner_id"]].append({"date": r, "order": o["order_no"], "rank": 1,
                "kind": "open_order", "early": False,
                "short": f"{kind} order {o['order_no']}, {nice(r)}",
                "why": f"Open {kind.lower()} order {o['order_no']} for {nice(r)}, not yet processed",
                "text": f"Add to {kind.lower()} order {o['order_no']} for {nice(r)}"})
    for s in data["delivery"]:
        if to_date(s["date"]) == today and s["stop_type"] == "Delivery":
            early = s["window_given"][:5] < "09:00"
            trips[s["who"]].append({"date": today, "order": s["order_no"], "rank": 0,
                "kind": "delivery_today", "early": early, "time": s["window_given"][:5],
                "short": f"Delivery {s['order_no']}, {s['window_given']}",
                "why": f"Delivery stop listed today, driver window {s['window_given']} "
                       f"(order {s['order_no']})",
                "text": f"Add to today's delivery, order {s['order_no']}, driver window {s['window_given']}"
                        + (" (early window: check dispatch)" if early else "")})

    # Notes partners left about freezer space.
    no_freezer = {o["partner_id"] for o in data["orders"]
                  if re.search(r"freezer", o.get("comment_box", ""), re.I)
                  and re.search(r"\b(no|full|dont|don't)\b", o.get("comment_box", ""), re.I)}

    pallets = []
    for row in data["inventory"]:
        rule = rules.get(row["item_code"])
        calc = date_calc(row, rule, today)
        if row.get("_hold"):  # a value on this row can't be read: staff look at it
            calc.update(deadline=None, basis=row["_hold"], source="hold", confidence="No date on record")
        deadline, basis = calc["deadline"], calc["basis"]
        on_hand = int(to_num(row["cases_on_hand"]))
        promised = min(on_hand, int(to_num(row["cases_on_open_orders"])))
        p = {
            "pallet_id": row["pallet_id"], "item_code": row["item_code"],
            "item": row["item_description"], "category": row["category"], "storage": row["storage"],
            "source": row["source"], "location": row["location"], "posted": row["posted_to_portal"],
            "on_hand": on_hand, "promised": promised, "balance": on_hand - promised,
            "lbs": to_num(row["lbs"]), "lbs_per_case": (to_num(row["lbs"]) / on_hand) if on_hand else 0,
            "deadline": deadline, "basis": basis,
            "days_left": (deadline - today).days if deadline else None,
            "can_split": (rule or {}).get("can_split", "yes") != "no",
            "rule_missing": rule is None, "flags": [], "offers": [], "backups": [], "unplaced": 0,
            "last_distribution": None, "_today": today,  # _today is internal: used by why_lines
            "confidence": calc["confidence"],
            "needs_label": calc["source"] == "needs_label",
            "printed": calc["label"],
            "freeze_option": (rule or {}).get("freeze_option") == "yes",
            "calc": {"printed": nice(calc["label"]) or "None on the pallet record",
                     "pickup": nice(calc["pickup"]) or "Not on record",
                     "rule": calc["rule"] or "None", "result": nice(deadline) or "Not calculated",
                     "mapping": calc["confidence"] or "Not needed"},
        }
        pickup, sorted_on = to_date(row["donation_date_on_record"]), to_date(row["sorted_on"])
        if sorted_on and pickup and pickup < sorted_on:
            p["flags"].append(f"Sorted box: picked up {nice(pickup)}, sorted {nice(sorted_on)}. "
                              "Age counts from the pickup.")
        if row["posted_to_portal"].strip().lower() != "yes":
            p["flags"].append("Not on the portal")
        if rule is None:
            p["flags"].append("No rule for this item code")
        if (rule or {}).get("mixed_pallet") == "yes":
            p["flags"].append("Mixed pallet: the date on each box decides. Check the boxes when pulling.")
        label = to_date(row["date_on_label"])
        p["in_grace"] = bool(label and deadline and label < today <= deadline)
        if calc["source"] == "prepared":
            p["flags"].append("Counted from the store pickup date: the prepared date is not on the export. "
                              "A prepared date on the box decides.")
            if p["in_grace"]:
                p["flags"].append(f"Past the provider's best-by date ({nice(label)}). "
                                  "Staff count from the prepared date instead.")
        elif p["in_grace"]:
            p["flags"].append(f"Past its label date ({nice(label)}) but inside the MCFB grace period")
        if p["needs_label"]:
            p["group"] = "label_needed"
            if promised:
                p["flags"].append(f"Confirm the label before loading: {promised} cases are on open orders")
        elif p["days_left"] is None:
            p["group"] = "nonfood" if basis.startswith("Non-food") else "no_date"
        elif p["days_left"] < 0:
            p["group"] = "check_first"
            if promised:
                p["flags"].append(f"Staff check before loading: {promised} cases are on open orders")
        elif p["days_left"] <= horizon:
            p["group"] = "to_place" if p["balance"] > 0 else "promised"
            if p["freeze_option"]:
                p["flags"].append("Option: staff can freeze this to extend its life past the date.")
            usable = [d for d in network_days if d <= deadline]
            p["last_distribution"] = usable[-1] if usable else None
            if p["group"] == "to_place" and is_tefap(row):
                p["group"] = "tefap"
                p["flags"].append("USDA (TEFAP) food: staff place it with a partner approved for TEFAP.")
        else:
            p["group"] = "later"
        pallets.append(p)

    def eligible_partners(p):
        out = []
        for pid, info in partners.items():
            if info["type"] == "Mobile market host":
                continue
            flag = info.get("can_take_same_day_offer", "").strip().lower()
            if flag == "no":
                continue
            if p["storage"] == "Dry" and to_num(info["dry_storage_pallets"]) <= 0:
                continue
            if p["storage"] == "Refrigerated" and info["has_cooler"] != "yes":
                continue
            if p["storage"] == "Frozen" and (info["has_freezer"] != "yes" or pid in no_freezer):
                continue
            in_time = [d for d in dists.get(pid, []) if d["date"] <= p["deadline"]]
            if not in_time:
                continue
            tight = lambda d: d["date"] == today and d["start"] and d["start"] <= EARLY_DISTRIBUTION
            pick = lambda lst: next((d for d in lst if not tight(d)), lst[0])
            trip, dist = None, None
            for t in sorted(trips.get(pid, []), key=lambda t: (t["date"], t["rank"])):
                after = [d for d in in_time if d["date"] >= t["date"]]
                if after:
                    trip, dist = t, pick(after)
                    break
            if trip:
                handoff, extra, trip_kind, short = trip["text"], 0, trip["kind"], trip["short"]
            elif info["gets_food_by"].startswith("Pickup"):
                dist, extra, handoff, trip_kind = pick(in_time), 1, "Needs an extra dock pickup", "extra_pickup"
                short = "Extra dock pickup"
            else:
                dist, extra, handoff, trip_kind = pick(in_time), 2, "Needs a delivery added", "extra_delivery"
                short = "Delivery to add"
            since = trip["date"] if trip else today
            households = sum(d["households"] for d in in_time if d["date"] >= since)
            notes = []
            if tight(dist):
                notes.append(f"distributes at {dist['start']} today: tight")
            if flag == "call first":
                notes.append("call first")
            if flag == "":
                notes.append("same-day ability unknown")
            out.append({"partner_id": pid, "flag": flag, "extra_trip": extra, "handoff": handoff,
                        "order": trip["order"] if trip else "", "dist": dist,
                        "households": households, "notes": notes, "trip_kind": trip_kind, "short": short,
                        "trip_why": trip["why"] if trip else "", "trip_time": trip.get("time", "") if trip else "",
                        "early": bool(trip and trip["early"]),
                        "rank": FLAG_ORDER.get(flag, 2) * 3 + extra})
        return out

    # Allocate across the whole morning: earliest last chance first, fewest options first.
    reserved_lbs = defaultdict(float)
    to_place = [p for p in pallets if p["group"] == "to_place"]
    for p in to_place:
        p["_eligible"] = eligible_partners(p)
    to_place.sort(key=lambda p: (p["last_distribution"] or p["deadline"], p["deadline"],
                                 len(p["_eligible"]), p["pallet_id"]))
    for p in to_place:
        ranked = sorted(p.pop("_eligible"),
                        key=lambda e: (e["rank"], e["dist"]["date"], reserved_lbs[e["partner_id"]],
                                       e["partner_id"]))
        remaining, used = p["balance"], set()

        def room(e):
            if not ask or not p["lbs_per_case"]:
                return remaining
            return int((e["households"] * ask - reserved_lbs[e["partner_id"]]) // p["lbs_per_case"])

        def offer(e, cases, note=""):
            nonlocal remaining
            why, caution = why_lines(p, e)
            p["offers"].append({
                "why": why, "caution": caution, "trip_kind": e["trip_kind"], "trip_time": e["trip_time"],
                "handoff_short": e["short"],
                "offer_id": f"{p['pallet_id']}-{e['partner_id']}", "pallet_id": p["pallet_id"],
                "partner_id": e["partner_id"], "cases": cases,
                "lbs": round(cases * p["lbs_per_case"]), "handoff": e["handoff"], "order": e["order"],
                "distribution": e["dist"], "same_day": e["flag"] or "unknown",
                "notes": e["notes"] + ([note] if note else []),
            })
            reserved_lbs[e["partner_id"]] += cases * p["lbs_per_case"]
            used.add(e["partner_id"])
            remaining -= cases

        if p["can_split"]:
            for e in ranked:
                if remaining <= 0 or len(p["offers"]) >= MAX_OFFERS_PER_PALLET:
                    break
                cases = min(remaining, room(e))
                if cases >= min(MIN_OFFER_CASES, remaining):
                    offer(e, cases)
        elif ranked:
            fits = [e for e in ranked if room(e) >= remaining]
            if fits:
                offer(fits[0], remaining, "whole pallet: cannot be split")
            else:
                offer(ranked[0], remaining, "whole pallet: cannot be split, larger than the usual ask")
        spare = [e for e in ranked if e["partner_id"] not in used]
        spare.sort(key=lambda e: room(e) < MIN_OFFER_CASES)  # partners with room left come first
        p["backups"] = [{"partner_id": e["partner_id"], "handoff": e["handoff"],
                         "distribution": e["dist"], "same_day": e["flag"] or "unknown",
                         "trip_kind": e["trip_kind"], "why": why_lines(p, e)[0]}
                        for e in spare[:2]]
        p["unplaced"] = remaining

    # Comments to review. An order without an added line may still have been handled.
    handled = {l["order_no"] for l in data["order_lines"]
               if l["line_result"].startswith(("added by warehouse", "placeholder"))}
    requests = []
    for o in data["orders"]:
        r, comment = to_date(o["requested_date"]), o.get("comment_box", "").strip()
        if not comment or not r or r < today or (r - today).days > horizon:
            continue
        if o["order_no"] in handled or o["status"] == "Confirmed":
            continue
        asked, matches = [], []
        for word, (pattern, fits) in REQUEST_WORDS.items():
            if re.search(pattern, comment, re.I):
                found = [p for p in to_place if fits(p) and p["deadline"] >= r]
                if found:
                    asked.append(word)
                    matches += found[:2]
        if matches:
            flag = partners.get(o["partner_id"], {}).get("can_take_same_day_offer", "")
            requests.append({
                "order_no": o["order_no"], "partner_id": o["partner_id"], "date": r,
                "kind": o["delivery_or_pickup"], "status": o["status"], "comment": comment,
                "asked": ", ".join(asked), "same_day": flag or "unknown",
                "pallets": [(p["pallet_id"], p["item"], p["balance"], p["location"]) for p in matches],
            })
    requests.sort(key=lambda x: (x["date"], x["order_no"]))

    last_day = today + dt.timedelta(days=horizon)
    markets = [dict(d, partner_id=pid) for pid, lst in dists.items()
               if partners.get(pid, {}).get("type") == "Mobile market host"
               for d in lst if d["date"] <= last_day]
    markets.sort(key=lambda d: d["date"])

    plan = {"today": today, "horizon": horizon, "ask": ask, "reply_by": reply_by, "pallets": pallets,
            "warnings": warnings,
            "requests": requests, "markets": markets, "network_days": network_days}
    verify_plan(plan, data)
    return plan


def verify_plan(plan, data):
    """Checks that must hold on every run. A failure stops the run."""
    partners = data["partners"]
    cancelled = {(c["partner_id"], c["date"]) for c in data["calendar"]
                 if c.get("cancelled", "").strip().lower() == "yes"}
    for p in plan["pallets"]:
        offered = sum(o["cases"] for o in p["offers"])
        if p["group"] == "to_place":
            assert p["promised"] + offered + p["unplaced"] == p["on_hand"], p["pallet_id"]
        else:
            assert not p["offers"], f"{p['pallet_id']} is not in the offer pool"
        for o in p["offers"]:
            info = partners[o["partner_id"]]
            assert info.get("can_take_same_day_offer", "").strip().lower() != "no", o["offer_id"]
            assert (o["partner_id"], o["distribution"]["date"].isoformat()) not in cancelled
            assert o["distribution"]["date"] <= p["deadline"], o["offer_id"]
            assert o["cases"] > 0


# ---------------------------------------------------------------- decisions
def parse_reply(text, offered):
    """'' = no answer yet, 'PASS', 'YES' (all), or 'YES 12'."""
    t = (text or "").strip().upper()
    if t == "":
        return "pending", 0
    if t == "PASS":
        return "passed", 0
    m = re.fullmatch(r"YES(?:\s+(\d+))?", t)
    if not m:
        raise ValueError(f"reply '{text}' is not YES, YES <cases> or PASS")
    n = int(m.group(1)) if m.group(1) else offered
    if n > offered:
        raise ValueError(f"reply '{text}' is more than the {offered} cases offered")
    if n == 0:
        return "passed", 0
    return "accepted", n


def apply_decisions(plan, decisions):
    """Overlay staff-recorded replies and approvals. Returns (pulls, waiting, open, errors)."""
    by_id = {d["offer_id"]: d for d in decisions}
    pulls, waiting, still_open, errors = [], [], [], []
    for p in plan["pallets"]:
        if p["group"] != "to_place":
            continue
        pending = accepted = approved = 0
        for o in p["offers"]:
            d = by_id.get(o["offer_id"], {})
            try:
                recorded = (d.get("cases_offered") or "").strip()
                if (d.get("reply") or "").strip() and recorded and int(float(recorded)) != o["cases"]:
                    raise ValueError(f"the plan changed since this reply was recorded "
                                     f"({recorded} cases then, {o['cases']} now): record it again")
                state, n = parse_reply(d.get("reply", ""), o["cases"])
                if state == "accepted" and n < o["cases"] and not p["can_split"]:
                    raise ValueError("this pallet cannot be split: reply must be YES for all or PASS")
            except ValueError as e:
                errors.append(f"{o['offer_id']}: {e}")
                state, n = "pending", 0
            o["state"], o["accepted"] = state, n
            o["approved"] = d.get("staff_approved", "").strip().lower() == "yes"
            if state == "pending":
                pending += o["cases"]
            elif state == "accepted":
                accepted += n
                approved += n if o["approved"] else 0
                (pulls if o["approved"] else waiting).append((p, o))
        remaining = p["balance"] - pending - accepted
        assert p["promised"] + pending + accepted + remaining == p["on_hand"], p["pallet_id"]
        assert remaining >= 0, p["pallet_id"]
        p["remaining"] = remaining            # free for a new offer
        p["pending"] = pending                # reserved in offers with no reply yet
        p["accepted_waiting"] = accepted - approved
        p["approved"] = approved
        if remaining > 0:
            still_open.append(p)
    pulls.sort(key=lambda po: (zone_key(po[0]["location"]), po[1]["partner_id"]))
    return pulls, waiting, still_open, errors


# ---------------------------------------------------------------- outputs
def write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


GROUP_NAMES = {
    "check_first": "Staff check first (past its date)",
    "to_place": "To place",
    "promised": "Fully promised",
    "no_date": "No date, or a value that can't be read: staff look",
    "tefap": "USDA (TEFAP) food: staff place it",
    "label_needed": "Frozen, no label date on record: cannot be passed out",
}


def write_move_list(plan, path):
    rows = []
    order = {"check_first": 0, "label_needed": 1, "tefap": 2, "to_place": 3, "promised": 4, "no_date": 5}
    listed = [p for p in plan["pallets"] if p["group"] in order]
    listed.sort(key=lambda p: (order[p["group"]], p["deadline"] or dt.date.max, p["pallet_id"]))
    for p in listed:
        first = "; ".join(f"{o['partner_id']} x{o['cases']}" for o in p["offers"])
        backup = "; ".join(b["partner_id"] for b in p["backups"])
        rows.append([GROUP_NAMES[p["group"]], p["pallet_id"], p["location"], p["item"], p["storage"],
                     p["source"], p["deadline"] or "", "" if p["days_left"] is None else p["days_left"],
                     p["basis"], nice(p["last_distribution"]), p["on_hand"], p["promised"], p["balance"],
                     round(p["balance"] * p["lbs_per_case"]), "yes" if p["can_split"] else "no",
                     first, backup, p["unplaced"], " | ".join(p["flags"])])
    write_csv(path, ["group", "pallet_id", "location", "item", "storage", "source", "last_good_day",
                     "days_left", "date_basis", "last_usable_distribution", "cases_on_hand",
                     "cases_on_open_orders", "cases_to_place", "lbs_to_place", "can_split",
                     "first_choice_partners", "backup_partners", "cases_with_no_match", "flags"], rows)


def all_offers(plan):
    return [(p, o) for p in plan["pallets"] for o in p["offers"]]


def write_decisions(plan, path):
    rows = [[o["offer_id"], p["pallet_id"], p["location"], p["item"], o["partner_id"], o["cases"],
             "yes" if p["can_split"] else "no", o["handoff"], "", ""]
            for p, o in all_offers(plan)]
    write_csv(path, ["offer_id", "pallet_id", "location", "item", "partner_id", "cases_offered",
                     "can_split", "handoff", "reply", "staff_approved"], rows)


def draft_groups(plan):
    by_partner = defaultdict(list)
    for p, o in all_offers(plan):
        by_partner[o["partner_id"]].append((p, o))
    return by_partner


def printed_note(p):
    """Tell the partner when the printed date has passed. States the rule used, not that food is safe."""
    if not p["in_grace"]:
        return ""
    return f" The printed date, {nice(p['printed'])}, has passed. This date comes from our food bank's date guide."


def answer_line(lines, reply_by):
    """When to answer by. A trip that starts at or before the usual time needs an earlier answer."""
    early = [o["trip_time"] for _, o in lines
             if re.fullmatch(r"\d\d:\d\d", o["trip_time"]) and o["trip_time"] <= reply_by]
    when = f"before {clock(min(early))}, when today's trip starts" if early else f"by {clock(reply_by)} today"
    return f"Please answer {when}. After that we may offer this food to another partner."


def draft_text(partner_id, lines, today, reply_by=REPLY_BY):
    """Fixed-template draft. Staff edit and send it themselves."""
    handoffs = sorted({o["handoff"] for _, o in lines})
    out = [f"## {partner_id}", "", f"Handoff: {'; '.join(handoffs)}", "",
           f"Subject: Same-day food offer for {nice(today)}", "",
           "Hello, we have short-dated food we can offer you today. Nothing is added unless you say yes.",
           ""]
    for i, (p, o) in enumerate(lines, 1):
        out.append(f"{i}. {p['item']}: {o['cases']} cases, about {o['lbs']} lb, {p['storage'].lower()}. "
                   f"Best handed out by {nice(p['deadline'])}.{printed_note(p)}")
    out += ["", "Please reply with one line per item:"]
    for i, (p, o) in enumerate(lines, 1):
        fewer = " (or a smaller number)" if p["can_split"] else ""
        out.append(f"  {i} YES {o['cases']}{fewer}   or   {i} PASS")
    out += ["", answer_line(lines, reply_by), "", "Thank you.", ""]
    return "\n".join(out)


def write_drafts(plan, path, drafts=None):
    by_partner = draft_groups(plan)
    parts = [f"# Offer drafts for {nice(plan['today'])}", "",
             "Drafts only. A staff member reviews, edits and sends each one. "
             "Partners are shown by ID; look up the contact in your own records.", ""]
    for pid in sorted(by_partner):
        parts.append((drafts or {}).get(pid) or
                     draft_text(pid, by_partner[pid], plan["today"], plan["reply_by"]))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return len(by_partner)


CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f8f7f2;color:#1c362d;font:15px/1.45 "Segoe UI",system-ui,sans-serif}
main{max-width:1360px;margin:auto;padding:32px clamp(16px,4vw,54px) 64px}
header,.actions,nav{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{justify-content:space-between;border-bottom:1px solid #c9d3cd;padding-bottom:16px}
header small{font-size:13px;font-weight:700;color:#226448;letter-spacing:.05em;text-transform:uppercase}
h1{font-size:clamp(24px,3vw,32px);line-height:1.2;letter-spacing:-.025em;margin:4px 0}
h2{font-size:22px;letter-spacing:-.02em;margin:34px 0 4px;line-height:1.25}
h3{font-size:18px;margin:22px 0 4px}
p{margin:14px 0}
.note{color:#465861;margin:0 0 12px}
.gap{padding:12px 16px;background:#fff3df;border-left:4px solid #bb632b}
a{color:#226448;text-underline-offset:3px}
.actions a,button{display:inline-block;border:1px solid #226448;border-radius:8px;padding:10px 16px;
font:600 14px/1.4 "Segoe UI",system-ui,sans-serif;cursor:pointer;background:white;color:#226448}
.actions a{color:white;background:#226448;text-decoration:none}
.actions a:hover,button:hover{background:#1c362d;color:white}
nav{gap:8px 24px;font-weight:600;font-size:14px}
:focus-visible{outline:3px solid #b45620;outline-offset:3px}
[id]{scroll-margin-top:20px}
.scroll{overflow:auto;border:1px solid #d4ddd6;border-radius:10px;background:white}
table{border-collapse:collapse;width:100%;min-width:740px;font-size:14px;color:#2c3f46;font-variant-numeric:tabular-nums}
th,td{text-align:left;vertical-align:top;padding:10px 12px;border-bottom:1px solid #dce3df}
th{background:#e6eee8;color:#1c362d;font-weight:650}
td{white-space:pre-line;overflow-wrap:break-word}
table:not(.plans) td:nth-child(-n+2){white-space:nowrap}
tbody tr:nth-child(even){background:#f8faf8}
tbody tr:hover{background:#edf5ed}
td:first-child{color:#1c362d;font-weight:650}
.num{text-align:right}
.plans{min-width:1040px;table-layout:fixed}
.plans th:nth-child(1){width:16%}
.plans th:nth-child(2){width:13%}
.plans th:nth-child(3){width:11%}
.plans th:nth-child(4){width:26%}
.plans th:nth-child(5){width:12%}
.plans td:nth-child(2)::first-line,.plans td:nth-child(3)::first-line{font-weight:700;color:#1c362d}
@page{size:letter landscape;margin:10mm;
  @bottom-right{content:"Morning Move     " counter(page) " / " counter(pages);font:9pt "Segoe UI",sans-serif}}
@media print{
  body{background:white;font-size:10pt;color:black}
  main{max-width:none;padding:0}
  header{padding-bottom:6px}
  h1{font-size:17pt} h2{font-size:13pt;margin-top:14px} h3{font-size:11pt;margin-top:10px}
  p,.note,.gap{margin:4px 0 8px;padding:0;border:0;color:black}
  .actions,nav{display:none}
  .scroll{display:contents}
  table,.plans{min-width:0;font-size:9pt;line-height:1.25;color:black}
  th,td{padding:4px 5px;border:1px solid #999}
  thead{display:table-header-group}
  h2,h3,.note,thead{break-after:avoid}
  tr{break-inside:avoid}
}
"""


def esc(x):
    return html.escape(str(x))


def table(header, rows, cls=""):
    number = {"Days left", "Cases", "Cases free", "On order", "Households", "Pallets planned"}
    attrs = [" class='num'" if h in number else "" for h in header]
    head = "".join(f"<th scope='col'{attr}>{esc(h)}</th>" for h, attr in zip(header, attrs))
    body = "".join("<tr>" + "".join(f"<td{a}>{esc(c)}</td>" for c, a in zip(r, attrs)) + "</tr>" for r in rows)
    if not body:
        body = f"<tr><td colspan='{len(header)}'>None today.</td></tr>"
    return (f"<div class='scroll' tabindex='0'><table class='{cls}'><thead><tr>{head}</tr></thead>"
            f"<tbody>{body}</tbody></table></div>")


def holds(plan):
    return sorted((p for p in plan["pallets"] if p["group"] == "check_first" and p["promised"]),
                  key=lambda p: zone_key(p["location"]))


ZONE_NAMES = {0: "Dock", 1: "Cooler", 2: "Dry racks", 3: "Freezer", 9: "Other"}

SHEET_CSS = """
.ps{font:14px/1.3 "Segoe UI",system-ui,sans-serif;font-variant-numeric:tabular-nums;
color:#000;background:white;min-width:680px}
.ps *{box-sizing:border-box}
.ps h1{font-size:23px;font-weight:700;margin:0;letter-spacing:-.02em;color:black}
.ps .sub{font-size:13px;margin:4px 0 12px;break-after:avoid}
.ps table{border-collapse:collapse;width:100%;margin:0}
.ps thead{display:table-header-group}
.ps thead,.ps .zone,.ps .hold p,.ps .hold h2,.ps .hold h3{break-after:avoid}
.ps tr{break-inside:avoid}
.ps th,.ps td{border:1px solid #555;padding:5px;text-align:left;vertical-align:middle;
font-size:13px;line-height:1.2;color:black;background:white}
.ps th{font-size:12px;font-weight:700;background:#eee;border-bottom:2px solid black}
.ps th:first-child,.ps td:first-child:not([colspan]){text-align:center;width:45px}
.ps td.loc,.ps td.rack,.ps td.qty{font-size:17px;font-weight:750;white-space:nowrap}
.ps td.qty,.ps th:nth-child(3){text-align:right}
.ps td.out{width:20%;white-space:normal}
.ps td:nth-child(5){white-space:nowrap}
.ps tr.zone td{border-top:2px solid black;font-weight:700;font-size:12px;letter-spacing:.08em;
text-transform:uppercase;padding:3px 5px}
.ps .tick{display:inline-block;width:18px;height:18px;border:1.6px solid black;vertical-align:middle}
.ps td.ini{width:55px}
.ps td.note{width:12%;border-radius:0}
.ps .hold{border:3px double black;padding:10px 12px 12px;margin-top:18px;break-inside:avoid}
.ps .hold h2{font-size:17px;margin:0 0 3px;text-transform:uppercase;letter-spacing:.04em;color:black}
.ps .hold h3{font-size:15px;margin:12px 0 3px;color:black}
.ps .hold p{margin:0 0 8px;font-size:13px;color:black}
.ps .hold td:nth-child(2){width:14%}
.ps .hold td:nth-child(3){width:13%}
.ps .hold td.ini{width:13%}
.ps .lines{display:flex;align-items:end;gap:10px;margin:15px 0 0;font-size:13px}
.ps .lines span{flex:1;border-bottom:1px solid black;height:22px}
@media print{
  .ps{min-width:0}
  .ps th,.ps td{padding:5px 4px}
}
"""


def sheet_html(day, pull_rows, hold_rows, printed, label_rows=()):
    """One page for the warehouse lead. pull_rows and hold_rows are lists of dicts."""
    cases = sum(r["cases"] for r in pull_rows)
    lines = len(pull_rows)
    total = f"{lines} approved line{'s' if lines != 1 else ''}, {cases} case{'s' if cases != 1 else ''}"
    out = [f"<div class='ps'><h1>Warehouse pull sheet for {esc(day)}</h1>",
           f"<p class='sub'><b>{total}.</b> Printed {esc(printed)}. "
           "Pull only the quantities accepted by partners and approved by staff.</p>"]
    if pull_rows:
        out.append("<table><thead><tr><th>Done</th><th>Location</th><th>Cases</th><th>Item</th><th>Pallet</th>"
                   "<th>Partner</th><th>Goes out with</th><th>Initials</th><th>Notes</th></tr></thead><tbody>")
        zone = None
        for r in pull_rows:
            z = zone_key(r["loc"])[0]
            if z != zone:
                zone = z
                out.append(f"<tr class='zone'><td colspan='9'>{ZONE_NAMES.get(z, 'Other')}</td></tr>")
            out.append(f"<tr><td><span class='tick'></span></td><td class='loc'>{esc(r['loc'])}</td>"
                       f"<td class='qty'>{r['cases']}</td><td>{esc(r['item'])}</td><td>{esc(r['pallet'])}</td>"
                       f"<td><b>{esc(r['partner'])}</b></td><td class='out'>{esc(r['handoff'])}</td>"
                       "<td class='ini'></td><td class='note'></td></tr>")
        out.append("</tbody></table>")
    else:
        out.append("<p class='empty-pulls'><b>No approved pulls yet.</b> Nothing moves for a same-day offer until staff approve it.</p>")
    out.append("<div class='hold'><h2>Do not load until checked</h2>"
               "<p>These cases are on open orders. Staff must check each pallet and initial the row before loading.</p>"
               "<h3>Past the date on record</h3>")
    if hold_rows:
        out.append("<table><thead><tr><th>Checked</th><th>Location</th><th>Cases on orders</th><th>Item</th>"
                   "<th>Pallet</th><th>Date basis</th><th>Staff initials</th></tr></thead><tbody>")
        for r in hold_rows:
            out.append(f"<tr><td><span class='tick'></span></td><td class='loc'>{esc(r['loc'])}</td>"
                       f"<td class='qty'>{r['cases']}</td><td>{esc(r['item'])}</td><td>{esc(r['pallet'])}</td>"
                       f"<td>{esc(r['basis'])}</td><td class='ini'></td></tr>")
        out.append("</tbody></table>")
    else:
        out.append("<p>None today.</p>")
    if label_rows:
        out.append("<h3>Frozen food with no label date on record</h3>"
                   "<p>Confirm a label is on each product. Frozen food with no label cannot be passed out.</p>"
                   "<table><thead><tr><th>Checked</th><th>Location</th><th>Cases on orders</th><th>Item</th>"
                   "<th>Pallet</th><th>Staff initials</th></tr></thead><tbody>")
        for r in label_rows:
            out.append(f"<tr><td><span class='tick'></span></td><td class='rack'>{esc(r['loc'])}</td>"
                       f"<td class='qty'>{r['cases']}</td><td>{esc(r['item'])}</td><td>{esc(r['pallet'])}</td>"
                       "<td class='ini'></td></tr>")
        out.append("</tbody></table>")
    out.append("</div><p class='lines'>Exceptions or changes <span></span></p></div>")
    return "".join(out)


def hold_rows(plan):
    return [{"loc": p["location"], "pallet": p["pallet_id"], "item": p["item"], "cases": p["promised"],
             "basis": p["basis"]} for p in holds(plan)]


def label_rows(plan):
    """Frozen pallets with no label date on record that have cases on open orders."""
    return [{"loc": p["location"], "pallet": p["pallet_id"], "item": p["item"], "cases": p["promised"]}
            for p in sorted((p for p in plan["pallets"] if p["group"] == "label_needed" and p["promised"]),
                            key=lambda p: zone_key(p["location"]))]


def write_pull_sheet(plan, pulls, path):
    today = plan["today"]
    rows = [{"loc": p["location"], "pallet": p["pallet_id"], "item": p["item"], "cases": o["accepted"],
             "partner": o["partner_id"], "handoff": o["handoff_short"]} for p, o in pulls]
    printed = dt.datetime.now().strftime("%b %d, %I:%M %p").replace(" 0", " ")
    page = (f"<!doctype html><html lang='en'><meta charset='utf-8'><title>Pull sheet {today}</title>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<style>{SHEET_CSS}"
            "@page{size:letter;margin:10mm;"
            '@bottom-right{content:"Warehouse pull sheet     " counter(page) " / " counter(pages);'
            'font:9pt "Segoe UI",sans-serif}} body{margin:0}'
            "@media screen{body{background:#f8f7f2;padding:24px}.ps{max-width:860px;margin:auto;padding:32px}}"
            ".screen-note{display:none}"
            # On a phone screen each row becomes a short block that needs no sideways scrolling:
            # rack, cases and item on the first line, then the pallet, partner and trip.
            # The tick, initials and notes columns are for a pen, so they stay on paper only.
            # Printing is not affected.
            "@media screen and (max-width:760px){"
            "body{padding:0}"
            ".ps{min-width:0;max-width:none;padding:16px 12px}"
            ".ps h1{font-size:20px}"
            ".ps table,.ps tbody{display:block}"
            ".ps thead,.ps td:first-child:not([colspan]),.ps td.ini,.ps td.note,.ps .lines{display:none}"
            ".ps tr{display:grid;grid-template-columns:auto auto 1fr;gap:2px 12px;align-items:baseline;"
            "border-bottom:1px solid #999;padding:8px 2px}"
            ".ps td{border:0!important;padding:0!important;width:auto!important;background:none}"
            ".ps td.loc,.ps td.rack,.ps td.qty{font-size:17px}"
            '.ps td.qty::after{content:" cases";font-size:12px;font-weight:400}'
            '.ps .hold td.qty::after{content:" on orders"}'
            ".ps td:nth-child(4){font-weight:600}"
            ".ps td:nth-child(5){grid-column:1/3;font-size:12px}"
            ".ps td:nth-child(6),.ps td.out{grid-column:3;font-size:13px}"
            '.ps>table td:nth-child(6)::before{content:"For "}'
            ".ps tr.zone{display:block;border-bottom:2px solid #000;padding:12px 2px 3px}"
            ".ps .hold{padding:10px}"
            ".screen-note{display:block;padding:10px 12px;font:13px/1.4 "
            '"Segoe UI",system-ui,sans-serif;color:#444}}'
            "</style><body>" + sheet_html(nice(today), rows, hold_rows(plan), printed, label_rows(plan))
            + "<p class='screen-note'>Shown as a list for reading on a small screen. The tick boxes, "
              "initials and notes columns are on the printed sheet.</p></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


def summary(plan):
    g = defaultdict(list)
    for p in plan["pallets"]:
        g[p["group"]].append(p)
    place = g["to_place"]
    return {
        "pallets": len(plan["pallets"]),
        "check_first": len(g["check_first"]), "holds": len(holds(plan)),
        "hold_cases": sum(p["promised"] for p in holds(plan)),
        "promised": len(g["promised"]), "no_date": len(g["no_date"]),
        "label_needed": len(g["label_needed"]), "tefap": len(g["tefap"]),
        "label_on_orders": sum(1 for p in g["label_needed"] if p["promised"]),
        "label_order_cases": sum(p["promised"] for p in g["label_needed"]),
        "to_place": len(place), "to_place_cases": sum(p["balance"] for p in place),
        "to_place_lbs": round(sum(p["balance"] * p["lbs_per_case"] for p in place)),
        "offered_cases": sum(o["cases"] for p in place for o in p["offers"]),
        "offers": sum(len(p["offers"]) for p in place),
        "partners_offered": len({o["partner_id"] for p in place for o in p["offers"]}),
        "unmatched_cases": sum(p["unplaced"] for p in place),
        "early": [p for p in place if p["last_distribution"] and p["last_distribution"] < p["deadline"]],
        "today": [p for p in place if p["last_distribution"] == plan["today"]],
        "proposed": sum(1 for p in place + g["check_first"] if p["confidence"] == "Proposed mapping"),
        "confirmed": sum(1 for p in place + g["check_first"] if p["confidence"] == "Staff-confirmed mapping"),
        "estimate": sum(1 for p in place + g["check_first"] if p["confidence"] == "Export estimate"),
        "no_chance": [p for p in place if not p["last_distribution"]],
    }


def write_report(plan, path):
    today, s = plan["today"], summary(plan)
    place = sorted((p for p in plan["pallets"] if p["group"] == "to_place"),
                   key=lambda p: (p["last_distribution"] or p["deadline"], p["deadline"], p["pallet_id"]))
    page = ["<!doctype html><html lang='en'><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Morning Move report for {today}</title><style>{CSS}</style><body><main>",
            "<header><div><small>Morning Move &nbsp; / &nbsp; Internal report</small>"
            f"<h1>{today.strftime('%A, %B %d, %Y').replace(' 0', ' ')}</h1></div>"
            "<div class='actions'><button onclick='window.print()'>Print report</button>"
            "<a href='approval_desk.html'>Open approval desk</a></div></header>",
            f"<p>Of {s['pallets']} pallets on the export, <b>{s['to_place']} short-life pallets need placement</b> "
            f"({s['to_place_cases']:,} available cases, about {s['to_place_lbs']:,} lb). "
            f"{s['check_first']} are past the date on record. {s['promised']} in the planning window are fully promised.</p>",
            "<p class='note'>This snapshot excludes replies and approvals. Use the approval desk to record "
            "decisions and print the warehouse sheet. Staff decide food safety and destination.</p>"]
    for w in plan["warnings"]:
        page.append(f"<p class='gap'><b>Check the exports.</b> {esc(w)}</p>")
    if s["early"]:
        cases = sum(p["balance"] for p in s["early"])
        page.append(f"<p class='gap'><b>{len(s['early'])} pallets ({cases:,} cases) need an earlier handoff.</b> "
                    "Their last available partner distribution falls before the estimated deadline.</p>")

    page.append("<nav aria-label='Report sections'><a href='#checks'>Staff checks</a>"
                "<a href='#place'>Pallets to place</a>"
                + ("<a href='#markets'>Mobile markets</a>" if plan["markets"] else "")
                + ("<a href='#requests'>Order requests</a>" if plan["requests"] else "")
                + ("<a href='#grace'>Grace periods</a>" if any(p["in_grace"] for p in plan["pallets"]) else "")
                + "</nav>")
    page.append("<h2 id='checks'>Staff check first</h2><p class='note'>These pallets are past the date on "
                "record and excluded from offers. Check cases on open orders before loading.</p>")
    rows = [[p["location"], p["pallet_id"], p["item"], p["promised"], p["balance"],
             p["days_left"], p["basis"], "\n".join(p["flags"])]
            for p in sorted((p for p in plan["pallets"] if p["group"] == "check_first"),
                            key=lambda p: (-p["promised"], p["days_left"]))]
    page.append(table(["Location", "Pallet", "Item", "On order", "Cases free", "Days left", "Date basis",
                       "Staff notes"], rows))

    need = sorted((p for p in plan["pallets"] if p["group"] == "label_needed"),
                  key=lambda p: (-p["promised"], zone_key(p["location"])))
    if need:
        page.append("<h3>Frozen food with no label date on record</h3><p class='note'>Check each product for a "
                    "label. Frozen food with no label cannot be passed out. These pallets are excluded from offers.</p>")
        page.append(table(["Location", "Pallet", "Item", "Source", "Cases", "On order"],
                          [[p["location"], p["pallet_id"], p["item"], p["source"], p["on_hand"],
                            p["promised"]] for p in need]))

    tefap = [p for p in plan["pallets"] if p["group"] == "tefap"]
    if tefap:
        page.append("<h3>USDA (TEFAP) food</h3><p class='note'>Not offered automatically. Staff place it with a "
                    "partner approved for TEFAP. The exports do not say which partners are approved.</p>")
        page.append(table(["Location", "Pallet", "Item", "Cases free", "Last good day", "Date basis"],
                          [[p["location"], p["pallet_id"], p["item"], p["balance"], nice(p["deadline"]),
                            p["basis"]] for p in tefap]))

    page.append("<h2 id='place'>Pallets to place</h2><p class='note'>Sorted by the last available distribution. "
                "Totals exclude open orders. Only unmatched cases are free for new offers. "
                "Call a backup if a first choice passes.</p>")
    rows = []
    for p in place:
        first = "\n\n".join(
            f"{o['partner_id']} ({o['cases']} cases)\n{o['handoff']}. Distributes "
            f"{nice(o['distribution']['date'])} {o['distribution']['start']}"
            + (f" ({', '.join(o['notes'])})" if o["notes"] else "") for o in p["offers"]) or "No match"
        backup = "\n\n".join(f"{b['partner_id']}\n{b['handoff'].split(',')[0]}" for b in p["backups"])
        timing = nice(p["last_distribution"]) or "None in time"
        split = "Can split" if p["can_split"] else "Keep together"
        rows.append([f"{p['item']}\n{p['pallet_id']}\n{p['location']}",
                     f"{timing}\nDeadline\n{nice(p['deadline'])}",
                     f"{p['balance']} total\n{split}\n{p['unplaced']} unmatched",
                     first, backup or "None", "\n\n".join([p["basis"], *p["flags"]])])
    page.append(table(["Item and rack", "Last distribution", "Cases", "First choice", "Backups",
                       "Date basis and notes"], rows, "plans"))

    if plan["markets"]:
        page.append("<h2 id='markets'>Mobile markets for Programs to review</h2><p class='note'>These stops "
                    "are excluded from automatic matches. Confirm spare room on the truck with Transportation.</p>")
        page.append(table(["Date", "Host", "Truck drop", "Doors", "Households", "Pallets planned"],
                          [[nice(m["date"]), m["partner_id"], m["drop"], m["start"], m["households"],
                            m["pallets_planned"]] for m in plan["markets"]]))

    if plan["requests"]:
        page.append("<h2 id='requests'>Requests on open orders</h2><p class='note'>These orders have no "
                    "line marked as an addition or placeholder. Check whether the request was already handled. "
                    "No offer was drafted from a comment.</p>")
        page.append(table(["Order", "Partner", "For", "Status", "What they wrote", "Claude's reading",
                           "Same-day flag", "Short-life pallets that fit"],
                          [[r["order_no"], r["partner_id"], f"{r['kind']} {nice(r['date'])}", r["status"],
                            r["comment"], r.get("reading") or "—", r["same_day"] or "Unknown",
                            "\n".join(f"{pid} {item} ({loc})" for pid, item, _, loc in r["pallets"])]
                           for r in plan["requests"]]))

    grace = sorted((p for p in plan["pallets"] if p["in_grace"]), key=lambda p: p["deadline"])
    if grace:
        page.append("<h2 id='grace'>Past the label date, inside the mapped grace period</h2><p class='note'>"
                    "The selected MCFB guide rule extends the date. Staff confirm the rule and decide whether "
                    "the food can go out.</p>")
        page.append(table(["Location", "Pallet", "Item", "Cases", "Guide window ends", "Date basis"],
                          [[p["location"], p["pallet_id"], p["item"], p["on_hand"], p["deadline"].isoformat(),
                            p["basis"]] for p in grace]))

    no_date = [p for p in plan["pallets"] if p["group"] == "no_date"]
    if no_date:
        page.append("<h2>No date, or a value that can't be read</h2>")
        page.append(table(["Location", "Pallet", "Item", "Cases", "Why"],
                          [[p["location"], p["pallet_id"], p["item"], p["on_hand"], p["basis"]] for p in no_date]))
    page.append("</main></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(page))


def briefing(plan):
    """A few plain sentences, most consequential first. Built from the counts, not written by a model."""
    s = summary(plan)
    place = sorted((p for p in plan["pallets"] if p["group"] == "to_place"),
                   key=lambda p: (p["last_distribution"] or p["deadline"], p["deadline"], p["pallet_id"]))
    count = lambda n, word: f"{n} {word}" + ("" if n == 1 else "s")
    out = []
    if s["holds"]:
        out.append(f"{count(s['holds'], 'pallet')} past the date on record "
                   f"{'has' if s['holds'] == 1 else 'have'} {count(s['hold_cases'], 'case')} on open "
                   "orders. Check before anything is loaded.")
    if s["label_needed"]:
        line = (f"{count(s['label_needed'], 'frozen pallet')} "
                f"{'has' if s['label_needed'] == 1 else 'have'} no label date on record, and frozen "
                "food with no label cannot be passed out")
        if s["label_on_orders"]:
            line += (f": {s['label_on_orders']} of them have {count(s['label_order_cases'], 'case')} "
                     "on open orders, so confirm those labels first")
        out.append(line + ".")
    if s["today"]:
        n = len(s["today"])
        out.append(f"{count(n, 'pallet')} ({count(sum(p['balance'] for p in s['today']), 'case')}) "
                   f"{'has its' if n == 1 else 'have their'} last distribution today.")
    if s["early"]:
        n = len(s["early"])
        day = max(p["deadline"] for p in s["early"]).strftime("%A")
        last = max(p["last_distribution"] for p in s["early"]).strftime("%A")
        out.append(f"{count(n, 'pallet')} ({count(sum(p['balance'] for p in s['early']), 'case')}) "
                   f"{'is' if n == 1 else 'are'} good through {day}, but no partner distributes that "
                   f"day, so {last} is the last chance.")
    first = next((p for p in place if p["offers"]), None)
    if first:
        out.append(f"Start with {first['item'].title()} at {first['location']}: "
                   f"{first['offers'][0]['partner_id']} is the suggested first call.")
    return " ".join(out) or "Nothing short-dated needs placing today."


def plan_fingerprint(plan):
    """Changes whenever the offers change, so saved decisions are never applied to a different plan."""
    text = "|".join(sorted(f"{o['offer_id']}:{o['cases']}" for _, o in all_offers(plan)))
    return hashlib.sha1(text.encode()).hexdigest()[:10]


def write_desk(plan, path, template_path, drafts=None):
    """Single-file approval page: record replies, approve, print the pull sheet. No server."""
    today, s = plan["today"], summary(plan)
    when = lambda d: f"{nice(d['date'])} {d['start']}".strip()
    place = sorted((p for p in plan["pallets"] if p["group"] == "to_place"),
                   key=lambda p: (p["last_distribution"] or p["deadline"], p["deadline"], p["pallet_id"]))
    groups = draft_groups(plan)
    gap = s["early"]
    past = lambda p: {"loc": p["location"], "id": p["pallet_id"], "item": p["item"],
                      "daysPast": -p["days_left"], "basis": p["basis"], "balance": p["balance"],
                      "promised": p["promised"], "conf": p["confidence"], "calc": p["calc"]}
    check = sorted((p for p in plan["pallets"] if p["group"] == "check_first"),
                   key=lambda p: (-p["promised"], p["days_left"]))
    data = {
        "today": nice(today), "todayLong": today.strftime("%A, %B %d").replace(" 0", " "),
        "iso": today.isoformat(), "fingerprint": plan_fingerprint(plan),
        "briefing": briefing(plan), "ask": plan["ask"], "warnings": plan["warnings"],
        "summary": {
            **{k: s[k] for k in ("to_place", "to_place_cases", "to_place_lbs", "offers",
                                 "partners_offered", "check_first", "holds", "hold_cases",
                                 "unmatched_cases", "proposed", "confirmed", "estimate",
                                 "label_needed", "label_on_orders", "label_order_cases")},
            "grace": sum(1 for p in plan["pallets"] if p["in_grace"]),
            "gap_pallets": len(gap), "gap_cases": sum(p["balance"] for p in gap),
            "gap_day": max(p["deadline"] for p in gap).strftime("%A") if gap else "",
            "gap_last": max(p["last_distribution"] for p in gap).strftime("%A") if gap else "",
        },
        "pallets": [{
            "id": p["pallet_id"], "item": p["item"], "loc": p["location"], "storage": p["storage"],
            "onHand": p["on_hand"], "promised": p["promised"], "lbsPerCase": p["lbs_per_case"],
            "balance": p["balance"], "canSplit": p["can_split"], "deadline": nice(p["deadline"]),
            "lastDist": nice(p["last_distribution"]), "gap": p in gap,
            "lastIso": p["last_distribution"].isoformat() if p["last_distribution"] else "",
            "basis": p["basis"], "flags": p["flags"], "conf": p["confidence"], "calc": p["calc"],
            "unmatched": p["unplaced"], "freeze": p["freeze_option"],
            "offers": [{"id": o["offer_id"], "partner": o["partner_id"], "cases": o["cases"],
                        "lbs": o["lbs"], "handoff": o["handoff"], "short": o["handoff_short"],
                        "dist": when(o["distribution"]),
                        "sameDay": o["same_day"], "notes": o["notes"], "why": o["why"],
                        "caution": o["caution"], "extra": o["trip_kind"].startswith("extra")}
                       for o in p["offers"]],
            "backups": [{"partner": b["partner_id"], "handoff": b["handoff"],
                         "dist": when(b["distribution"]), "why": b["why"],
                         "extra": b["trip_kind"].startswith("extra")} for b in p["backups"]],
        } for p in place],
        "holds": hold_rows(plan), "labelLine": label_rows(plan),
        "labelNeeded": [{"loc": p["location"], "id": p["pallet_id"], "item": p["item"],
                         "source": p["source"], "cases": p["on_hand"], "promised": p["promised"]}
                        for p in sorted((p for p in plan["pallets"] if p["group"] == "label_needed"),
                                        key=lambda p: (-p["promised"], zone_key(p["location"])))],
        "checkFirst": [past(p) for p in check],
        "tefap": [{"loc": p["location"], "id": p["pallet_id"], "item": p["item"], "cases": p["balance"],
                   "deadline": nice(p["deadline"]), "basis": p["basis"], "conf": p["confidence"],
                   "calc": p["calc"]} for p in plan["pallets"] if p["group"] == "tefap"],
        "grace": [{"loc": p["location"], "id": p["pallet_id"], "item": p["item"],
                   "cases": p["on_hand"], "deadline": p["deadline"].strftime("%b %d, %Y"), "basis": p["basis"],
                   "conf": p["confidence"], "calc": p["calc"]}
                  for p in sorted((p for p in plan["pallets"] if p["in_grace"]),
                                  key=lambda p: p["deadline"])],
        "markets": [{"date": nice(m["date"]), "partner": m["partner_id"], "drop": m["drop"],
                     "start": m["start"], "households": m["households"],
                     "planned": m["pallets_planned"]} for m in plan["markets"]],
        "requests": [{"order": r["order_no"], "partner": r["partner_id"],
                      "when": f"{r['kind']} {nice(r['date'])}", "status": r["status"],
                      "comment": r["comment"], "reading": r.get("reading", ""),
                      "sameDay": r["same_day"],
                      "palletIds": [pid for pid, *_ in r["pallets"]]}
                     for r in plan["requests"]],
        # The ranked screen order differs from the numbered lines in a partner's draft.
        "drafts": [{"partner": pid, "offerIds": [o["offer_id"] for _, o in groups[pid]],
                    "text": (drafts or {}).get(pid) or
                            draft_text(pid, groups[pid], today, plan["reply_by"])}
                   for pid in sorted(groups)],
    }
    with open(template_path, encoding="utf-8") as f:
        page = f.read()
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    for marker in ("/*DATA*/null", "/*SHEET_CSS*/", "<!--WAREHOUSE-->"):
        assert marker in page, f"desk template is missing {marker}"
    with open(path, "w", encoding="utf-8") as f:
        sheet = sheet_html(nice(today), [], hold_rows(plan), "", label_rows(plan))
        f.write(page.replace("/*SHEET_CSS*/", SHEET_CSS).replace("<!--WAREHOUSE-->", sheet)
                .replace("/*DATA*/null", blob))


# ---------------------------------------------------------------- commands
def cmd_plan(args, today):
    data = load(args.data, args.rules)
    plan = build_plan(data, today, args.horizon, args.ask, args.reply_by)
    os.makedirs(args.out, exist_ok=True)
    out = lambda name: os.path.join(args.out, name)
    drafts, claude_note = None, "off (fixed templates)"
    if args.use_claude:
        try:
            import claude_layer
            for r in plan["requests"]:
                r.pop("reading", None)
            notes = claude_layer.read_comments(plan["requests"])
            for r in plan["requests"]:
                r["reading"] = notes.get(r["order_no"], "")
            groups = draft_groups(plan)
            templates = {pid: draft_text(pid, groups[pid], today, plan["reply_by"]) for pid in groups}
            drafts = claude_layer.phrase_drafts(templates, claude_layer.spanish_partners(data["orders"]))
            changed = sum(1 for pid in templates if drafts[pid] != templates[pid])
            claude_note = f"on ({len(notes)} comments read, {changed} of {len(templates)} drafts worded)"
        except Exception as e:  # any failure: carry on with the fixed templates
            drafts = None
            why = ("no ANTHROPIC_API_KEY set" if "authentication" in str(e).lower()
                   else f"{type(e).__name__}: {str(e)[:120]}")
            claude_note = f"skipped, using fixed templates ({why})"
    write_move_list(plan, out("move_list.csv"))
    write_report(plan, out("morning_report.html"))
    n_drafts = write_drafts(plan, out("offer_drafts.md"), drafts)
    here = os.path.dirname(os.path.abspath(__file__))
    write_desk(plan, out("approval_desk.html"), os.path.join(here, "desk_template.html"), drafts)
    decisions = out("decisions.csv")
    if os.path.exists(decisions) and not args.reset:
        print(f"Kept existing {decisions} (use --reset to start the morning over).")
    else:
        write_decisions(plan, decisions)
    s = summary(plan)
    print(f"Morning Move for {nice(today)}")
    print(f"  Staff check first : {s['check_first']} pallets "
          f"({s['holds']} with {s['hold_cases']} cases on open orders)")
    print(f"  Frozen, no label  : {s['label_needed']} pallets "
          f"({s['label_on_orders']} with {s['label_order_cases']} cases on open orders)")
    print(f"  USDA (TEFAP)      : {s['tefap']} held for staff to place")
    print(f"  Fully promised    : {s['promised']} pallets")
    print(f"  To place          : {s['to_place']} pallets, {s['to_place_cases']} cases, "
          f"about {s['to_place_lbs']:,} lb")
    print(f"  Offers drafted    : {s['offers']} offers to {s['partners_offered']} partners "
          f"({s['offered_cases']} cases), {n_drafts} drafts")
    print(f"  No match yet      : {s['unmatched_cases']} cases")
    print(f"  Requests in queue : {len(plan['requests'])}")
    print(f"  Claude            : {claude_note}")
    for w in plan["warnings"]:
        print(f"  CHECK THE EXPORTS : {w}")
    print(f"Wrote approval_desk.html, move_list.csv, morning_report.html, offer_drafts.md, "
          f"decisions.csv in {args.out}")
    return plan


def cmd_sheet(args, today):
    data = load(args.data, args.rules)
    plan = build_plan(data, today, args.horizon, args.ask, args.reply_by)
    decisions_path = os.path.join(args.out, "decisions.csv")
    if not os.path.exists(decisions_path):
        sys.exit("No decisions.csv yet. Run the plan step first.")
    pulls, waiting, still_open, errors = apply_decisions(plan, read_csv(decisions_path))
    write_pull_sheet(plan, pulls, os.path.join(args.out, "pull_sheet.html"))
    rows = [[p["pallet_id"], p["location"], p["item"], p["remaining"], nice(p["last_distribution"]),
             "; ".join(b["partner_id"] for b in p["backups"])] for p in still_open]
    write_csv(os.path.join(args.out, "still_to_place.csv"),
              ["pallet_id", "location", "item", "cases_still_to_place", "last_usable_distribution",
               "next_to_call"], rows)
    print(f"Pull sheet for {nice(today)}")
    print(f"  Approved pulls        : {len(pulls)} lines, {sum(o['accepted'] for _, o in pulls)} cases")
    print(f"  Accepted, not approved: {len(waiting)} (not printed)")
    print(f"  Still to place        : {sum(p['remaining'] for p in still_open)} cases "
          f"on {len(still_open)} pallets")
    for e in errors:
        print(f"  FIX IN decisions.csv  : {e}")
    return 1 if errors else 0


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["plan", "sheet"])
    ap.add_argument("--today", help="date of the inventory export, YYYY-MM-DD (default: today)")
    ap.add_argument("--data", default=os.path.join(here, "data"))
    ap.add_argument("--rules", default=os.path.join(here, "rules", "product_rules.csv"))
    ap.add_argument("--out", default=os.path.join(here, "outputs"))
    ap.add_argument("--horizon", type=int, default=HORIZON_DAYS)
    ap.add_argument("--ask", type=float, default=ASK_LBS_PER_HOUSEHOLD,
                    help="pounds per expected household used to spread offers; 0 = no limit")
    ap.add_argument("--reply-by", default=REPLY_BY, help="time partners are asked to answer by, 24-hour HH:MM")
    ap.add_argument("--reset", action="store_true", help="overwrite decisions.csv")
    ap.add_argument("--use-claude", action="store_true",
                    help="let Claude read comment boxes and word the drafts (needs ANTHROPIC_API_KEY)")
    args = ap.parse_args(argv)
    today = to_date(args.today) if args.today else dt.date.today()
    if not today:
        sys.exit("--today must look like 2026-12-11")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", args.reply_by):
        sys.exit("--reply-by must look like 08:30")
    if args.command == "plan":
        cmd_plan(args, today)
        return 0
    return cmd_sheet(args, today)


if __name__ == "__main__":
    sys.exit(main())
