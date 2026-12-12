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


def zone_key(location):
    zone = "DOCK" if location.upper().startswith("DOCK") else location[:1].upper()
    return (ZONE_ORDER.get(zone, 9), location)


# ---------------------------------------------------------------- loading
def load(data_dir, rules_path):
    j = lambda name: os.path.join(data_dir, name)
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


# ---------------------------------------------------------------- dates
def deadline_for(pallet, rule, today):
    """Return (last good day, plain-language basis). Staff make the food safety call."""
    rule = rule or {}
    if rule.get("label_guide_line") == "NON-FOOD":
        return None, "Non-food: no date needed"
    label = to_date(pallet.get("date_on_label"))
    pickup = to_date(pallet.get("donation_date_on_record")) or to_date(pallet.get("received_date"))
    grace = rule.get("label_grace_days", "")
    window = rule.get("pickup_window_days", "")
    both = rule.get("use_earlier_of_both", "") == "yes"
    options = []
    if label:
        if grace not in ("", "0"):
            options.append((label + dt.timedelta(days=int(grace)),
                            f"Label date {label} plus MCFB grace period ({rule['label_guide_line']})"))
        else:
            options.append((label, f"Label date {label}, no grace period in the MCFB guide"))
    if (pallet.get("source") == "Retail rescue" and window != "" and pickup
            and (not label or both)):
        options.append((pickup + dt.timedelta(days=int(window)),
                        f"Store pickup {pickup}. {rule['pickup_guide_line']}"))
    if options:
        return min(options)
    est = (pallet.get("est_days_left") or "").strip()
    if est not in ("", "n/a"):
        return today + dt.timedelta(days=int(float(est))), "Estimate on the export (not an MCFB rule)"
    return None, "No date on record"


# ---------------------------------------------------------------- planning
def build_plan(data, today, horizon=HORIZON_DAYS, ask=ASK_LBS_PER_HOUSEHOLD):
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
                "text": f"Add to today's dock pickup, order {o['order_no']} ({o['time_partner_chose']})"})
        elif r > today and o["status"] in ("Entered", "Reviewed"):
            trips[o["partner_id"]].append({"date": r, "order": o["order_no"], "rank": 1,
                "text": f"Add to {kind.lower()} order {o['order_no']} for {nice(r)}"})
    for s in data["delivery"]:
        if to_date(s["date"]) == today and s["stop_type"] == "Delivery":
            early = s["window_given"][:5] < "09:00"
            trips[s["who"]].append({"date": today, "order": s["order_no"], "rank": 0,
                "text": f"Add to today's delivery, order {s['order_no']}, driver window {s['window_given']}"
                        + (" (early window: check dispatch)" if early else "")})

    # Notes partners left about freezer space.
    no_freezer = {o["partner_id"] for o in data["orders"]
                  if re.search(r"freezer", o.get("comment_box", ""), re.I)
                  and re.search(r"\b(no|full|dont|don't)\b", o.get("comment_box", ""), re.I)}

    pallets = []
    for row in data["inventory"]:
        rule = rules.get(row["item_code"])
        deadline, basis = deadline_for(row, rule, today)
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
            "last_distribution": None,
        }
        pickup, sorted_on = to_date(row["donation_date_on_record"]), to_date(row["sorted_on"])
        if sorted_on and pickup and pickup < sorted_on:
            p["flags"].append(f"Sorted box: picked up {nice(pickup)}, sorted {nice(sorted_on)}. "
                              "Age counts from the pickup.")
        if row["posted_to_portal"].strip().lower() != "yes":
            p["flags"].append("Not on the portal")
        if rule is None:
            p["flags"].append("No rule for this item code")
        label = to_date(row["date_on_label"])
        p["in_grace"] = bool(label and deadline and label < today <= deadline)
        if p["in_grace"]:
            p["flags"].append(f"Past its label date ({nice(label)}) but inside the MCFB grace period")
        if p["days_left"] is None:
            p["group"] = "nonfood" if basis.startswith("Non-food") else "no_date"
        elif p["days_left"] < 0:
            p["group"] = "check_first"
            if promised:
                p["flags"].append(f"Staff check before loading: {promised} cases are on open orders")
        elif p["days_left"] <= horizon:
            p["group"] = "to_place" if p["balance"] > 0 else "promised"
            usable = [d for d in network_days if d <= deadline]
            p["last_distribution"] = usable[-1] if usable else None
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
                handoff, extra = trip["text"], 0
            elif info["gets_food_by"].startswith("Pickup"):
                dist, extra, handoff = pick(in_time), 1, "Needs an extra dock pickup"
            else:
                dist, extra, handoff = pick(in_time), 2, "Needs a delivery added"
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
                        "households": households, "notes": notes,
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
            p["offers"].append({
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
                         "distribution": e["dist"], "same_day": e["flag"] or "unknown"}
                        for e in spare[:2]]
        p["unplaced"] = remaining

    # Requests partners already typed on open orders that nobody has filled.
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

    plan = {"today": today, "horizon": horizon, "ask": ask, "pallets": pallets,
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
        pending = accepted = 0
        for o in p["offers"]:
            d = by_id.get(o["offer_id"], {})
            try:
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
                (pulls if o["approved"] else waiting).append((p, o))
        remaining = p["balance"] - pending - accepted
        assert p["promised"] + pending + accepted + remaining == p["on_hand"], p["pallet_id"]
        assert remaining >= 0, p["pallet_id"]
        p["remaining"] = remaining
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
    "no_date": "No date on record: staff look",
}


def write_move_list(plan, path):
    rows = []
    order = {"check_first": 0, "to_place": 1, "promised": 2, "no_date": 3}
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


def draft_text(partner_id, lines, today):
    """Fixed-template draft. Staff edit and send it themselves."""
    handoffs = sorted({o["handoff"] for _, o in lines})
    out = [f"## {partner_id}", "", f"Handoff: {'; '.join(handoffs)}", "",
           f"Subject: Same-day food offer for {nice(today)}", "",
           "Hello, we have short-dated food we can offer you today. Nothing is added unless you say yes.",
           ""]
    for i, (p, o) in enumerate(lines, 1):
        out.append(f"{i}. {p['item']}: {o['cases']} cases, about {o['lbs']} lb, {p['storage'].lower()}. "
                   f"Best handed out by {nice(p['deadline'])}.")
    out += ["", "Please reply with one line per item:"]
    for i, (p, o) in enumerate(lines, 1):
        fewer = " (or a smaller number)" if p["can_split"] else ""
        out.append(f"  {i} YES {o['cases']}{fewer}   or   {i} PASS")
    out += ["", "Thank you.", ""]
    return "\n".join(out)


def write_drafts(plan, path, drafts=None):
    by_partner = draft_groups(plan)
    parts = [f"# Offer drafts for {nice(plan['today'])}", "",
             "Drafts only. A staff member reviews, edits and sends each one. "
             "Partners are shown by ID; look up the contact in your own records.", ""]
    for pid in sorted(by_partner):
        parts.append((drafts or {}).get(pid) or draft_text(pid, by_partner[pid], plan["today"]))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return len(by_partner)


CSS = """
body{font-family:Arial,Helvetica,sans-serif;font-size:12px;color:#111;margin:18px}
h1{font-size:18px;margin:0 0 4px} h2{font-size:14px;margin:16px 0 4px;border-bottom:2px solid #111}
table{border-collapse:collapse;width:100%} th,td{border:1px solid #999;padding:3px 5px;text-align:left;vertical-align:top}
th{background:#eee} .num{text-align:right} .note{color:#444;margin:2px 0 6px} .box{width:18px}
.hold td{font-weight:bold} @media print{body{margin:8mm;font-size:10.5px} h2{break-after:avoid}}
"""


def esc(x):
    return html.escape(str(x))


def table(header, rows, cls=""):
    head = "".join(f"<th>{esc(h)}</th>" for h in header)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table class='{cls}'><tr>{head}</tr>{body}</table>"


def holds(plan):
    return sorted((p for p in plan["pallets"] if p["group"] == "check_first" and p["promised"]),
                  key=lambda p: zone_key(p["location"]))


def write_pull_sheet(plan, pulls, path):
    today = plan["today"]
    rows = [["", p["location"], p["pallet_id"], p["item"], o["accepted"], o["partner_id"], o["handoff"]]
            for p, o in pulls]
    hold_rows = [["", p["location"], p["pallet_id"], p["item"], p["promised"], p["basis"]]
                 for p in holds(plan)]
    page = [f"<!doctype html><meta charset='utf-8'><title>Pull sheet {today}</title><style>{CSS}</style>",
            f"<h1>Warehouse pull sheet: {nice(today)}</h1>",
            "<p class='note'>Only quantities a partner accepted and a staff member approved are listed. "
            "Sorted by rack location.</p>",
            "<h2>Pull for partners</h2>"]
    page.append(table(["Done", "Location", "Pallet", "Item", "Cases", "For partner", "Goes out with"], rows)
                if rows else "<p>No approved pulls yet.</p>")
    page.append("<h2>Staff check before loading</h2>"
                "<p class='note'>These pallets are past the date on record and have cases on open "
                "orders. A staff member decides before anything is loaded.</p>")
    page.append(table(["Checked", "Location", "Pallet", "Item", "Cases on open orders", "Date basis"],
                      hold_rows, "hold") if hold_rows else "<p>None today.</p>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(page))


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
        "to_place": len(place), "to_place_cases": sum(p["balance"] for p in place),
        "to_place_lbs": round(sum(p["balance"] * p["lbs_per_case"] for p in place)),
        "offered_cases": sum(o["cases"] for p in place for o in p["offers"]),
        "offers": sum(len(p["offers"]) for p in place),
        "partners_offered": len({o["partner_id"] for p in place for o in p["offers"]}),
        "unmatched_cases": sum(p["unplaced"] for p in place),
        "early": [p for p in place if p["last_distribution"] and p["last_distribution"] < p["deadline"]],
        "no_chance": [p for p in place if not p["last_distribution"]],
    }


def write_report(plan, path):
    today, s = plan["today"], summary(plan)
    place = sorted((p for p in plan["pallets"] if p["group"] == "to_place"),
                   key=lambda p: (p["last_distribution"] or p["deadline"], p["deadline"], p["pallet_id"]))
    page = [f"<!doctype html><meta charset='utf-8'><title>Morning Move {today}</title><style>{CSS}</style>",
            f"<h1>Morning Move: {nice(today)}</h1>",
            f"<p class='note'>{s['pallets']} pallets on the export. {s['to_place']} short-life pallets "
            f"to place ({s['to_place_cases']} cases, about {s['to_place_lbs']:,} lb). "
            f"{s['check_first']} past the date on record. {s['promised']} already fully promised. "
            "Suggestions only: staff make every food safety and placement decision.</p>"]
    if s["early"]:
        cases = sum(p["balance"] for p in s["early"])
        page.append(f"<p><b>Calendar gap:</b> {len(s['early'])} pallets ({cases} cases) have a last "
                    "distribution day earlier than their last good day, because no partner distributes "
                    "in between. The list below is ranked by the last distribution, not the date.</p>")

    page.append("<h2>1. Staff check first</h2><p class='note'>Past the date on record. Kept out of all "
                "offers. Rows marked with cases on open orders need a look before today's loading.</p>")
    rows = [[p["location"], p["pallet_id"], p["item"], p["days_left"], p["basis"], p["balance"],
             p["promised"] or "", " | ".join(p["flags"])]
            for p in sorted((p for p in plan["pallets"] if p["group"] == "check_first"),
                            key=lambda p: (-p["promised"], p["days_left"]))]
    page.append(table(["Location", "Pallet", "Item", "Days left", "Date basis", "Cases free",
                       "Cases on open orders", "Flags"], rows))

    page.append("<h2>2. To place</h2><p class='note'>First choices have cases reserved. Backups have "
                "nothing reserved and are only called if a first choice passes.</p>")
    rows = []
    for p in place:
        first = "; ".join(
            f"{o['partner_id']}: {o['cases']} cases. {o['handoff']}. Distributes "
            f"{nice(o['distribution']['date'])} {o['distribution']['start']}"
            + (f" ({', '.join(o['notes'])})" if o["notes"] else "") for o in p["offers"]) or "No match"
        backup = "; ".join(f"{b['partner_id']} ({b['handoff'].split(',')[0].lower()})" for b in p["backups"])
        rows.append([nice(p["last_distribution"]) or "none in time", nice(p["deadline"]), p["location"],
                     p["pallet_id"], p["item"], p["balance"], "yes" if p["can_split"] else "no",
                     first, backup, p["unplaced"] or "", p["basis"], " | ".join(p["flags"])])
    page.append(table(["Last distribution", "Last good day", "Location", "Pallet", "Item", "Cases free",
                       "Split?", "First choice", "Backups", "No match yet", "Date basis", "Flags"], rows))

    if plan["markets"]:
        page.append("<h2>3. Option for Programs: mobile markets</h2><p class='note'>Not matched "
                    "automatically. Planned pallets say nothing about spare room on the truck.</p>")
        page.append(table(["Date", "Host", "Truck drop", "Doors", "Households", "Pallets planned"],
                          [[nice(m["date"]), m["partner_id"], m["drop"], m["start"], m["households"],
                            m["pallets_planned"]] for m in plan["markets"]]))

    if plan["requests"]:
        page.append("<h2>4. Requests already in the queue</h2><p class='note'>Partners typed these on "
                    "open orders and no line has been added. No offer is drafted from them: staff decide.</p>")
        page.append(table(["Order", "Partner", "For", "Status", "What they wrote", "Claude's reading",
                           "Same-day flag", "Short-life pallets that fit"],
                          [[r["order_no"], r["partner_id"], f"{r['kind']} {nice(r['date'])}", r["status"],
                            r["comment"], r.get("reading", ""), r["same_day"],
                            "; ".join(f"{pid} {item} ({bal} free, {loc})" for pid, item, bal, loc in r["pallets"])]
                           for r in plan["requests"]]))

    grace = sorted((p for p in plan["pallets"] if p["in_grace"]), key=lambda p: p["deadline"])
    if grace:
        page.append("<h2>Past the label date, inside the MCFB grace period</h2><p class='note'>"
                    "The printed date has passed, but the food bank's own guide still allows these. "
                    "Listed so they are not written off by mistake.</p>")
        page.append(table(["Location", "Pallet", "Item", "Cases", "Good through", "Date basis"],
                          [[p["location"], p["pallet_id"], p["item"], p["on_hand"], nice(p["deadline"]),
                            p["basis"]] for p in grace]))

    no_date = [p for p in plan["pallets"] if p["group"] == "no_date"]
    if no_date:
        page.append("<h2>No date on record</h2>")
        page.append(table(["Location", "Pallet", "Item", "Cases"],
                          [[p["location"], p["pallet_id"], p["item"], p["on_hand"]] for p in no_date]))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(page))


def write_desk(plan, path, template_path, drafts=None):
    """Single-file approval page: record replies, approve, print the pull sheet. No server."""
    today, s = plan["today"], summary(plan)
    when = lambda d: f"{nice(d['date'])} {d['start']}".strip()
    place = sorted((p for p in plan["pallets"] if p["group"] == "to_place"),
                   key=lambda p: (p["last_distribution"] or p["deadline"], p["deadline"], p["pallet_id"]))
    groups = draft_groups(plan)
    gap = s["early"]
    data = {
        "today": nice(today), "iso": today.isoformat(),
        "summary": {
            **{k: s[k] for k in ("to_place", "to_place_cases", "to_place_lbs", "offers",
                                 "partners_offered", "check_first", "holds", "hold_cases",
                                 "unmatched_cases")},
            "grace": sum(1 for p in plan["pallets"] if p["in_grace"]),
            "gap_pallets": len(gap), "gap_cases": sum(p["balance"] for p in gap),
            "gap_day": nice(max(p["deadline"] for p in gap)) if gap else "",
            "gap_last": nice(max(p["last_distribution"] for p in gap)) if gap else "",
        },
        "pallets": [{
            "id": p["pallet_id"], "item": p["item"], "loc": p["location"], "storage": p["storage"],
            "balance": p["balance"], "canSplit": p["can_split"], "deadline": nice(p["deadline"]),
            "lastDist": nice(p["last_distribution"]),
            "lastIso": p["last_distribution"].isoformat() if p["last_distribution"] else "",
            "basis": p["basis"], "flags": p["flags"],
            "offers": [{"id": o["offer_id"], "partner": o["partner_id"], "cases": o["cases"],
                        "lbs": o["lbs"], "handoff": o["handoff"], "dist": when(o["distribution"]),
                        "sameDay": o["same_day"], "notes": o["notes"]} for o in p["offers"]],
            "backups": [{"partner": b["partner_id"], "handoff": b["handoff"].lower(),
                         "dist": when(b["distribution"])} for b in p["backups"]],
        } for p in place],
        "holds": [{"loc": p["location"], "id": p["pallet_id"], "item": p["item"],
                   "cases": p["promised"], "basis": p["basis"]} for p in holds(plan)],
        "checkFirst": [{"loc": p["location"], "id": p["pallet_id"], "item": p["item"],
                        "daysPast": -p["days_left"], "basis": p["basis"], "balance": p["balance"],
                        "promised": p["promised"]}
                       for p in sorted((p for p in plan["pallets"] if p["group"] == "check_first"),
                                       key=lambda p: (-p["promised"], p["days_left"]))],
        "grace": [{"loc": p["location"], "id": p["pallet_id"], "item": p["item"],
                   "cases": p["on_hand"], "deadline": nice(p["deadline"]), "basis": p["basis"]}
                  for p in sorted((p for p in plan["pallets"] if p["in_grace"]),
                                  key=lambda p: p["deadline"])],
        "markets": [{"date": nice(m["date"]), "partner": m["partner_id"], "drop": m["drop"],
                     "start": m["start"], "households": m["households"],
                     "planned": m["pallets_planned"]} for m in plan["markets"]],
        "requests": [{"order": r["order_no"], "partner": r["partner_id"],
                      "when": f"{r['kind']} {nice(r['date'])}", "status": r["status"],
                      "comment": r["comment"], "reading": r.get("reading", ""),
                      "sameDay": r["same_day"],
                      "pallets": "; ".join(f"{pid} {item} ({bal} free, {loc})"
                                           for pid, item, bal, loc in r["pallets"])}
                     for r in plan["requests"]],
        "drafts": [{"partner": pid, "items": len(groups[pid]),
                    "text": (drafts or {}).get(pid) or draft_text(pid, groups[pid], today)}
                   for pid in sorted(groups)],
    }
    with open(template_path, encoding="utf-8") as f:
        page = f.read()
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    assert "/*DATA*/null" in page, "desk template is missing its data marker"
    with open(path, "w", encoding="utf-8") as f:
        f.write(page.replace("/*DATA*/null", blob))


# ---------------------------------------------------------------- commands
def cmd_plan(args, today):
    data = load(args.data, args.rules)
    plan = build_plan(data, today, args.horizon, args.ask)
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
            templates = {pid: draft_text(pid, groups[pid], today) for pid in groups}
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
    print(f"  Fully promised    : {s['promised']} pallets")
    print(f"  To place          : {s['to_place']} pallets, {s['to_place_cases']} cases, "
          f"about {s['to_place_lbs']:,} lb")
    print(f"  Offers drafted    : {s['offers']} offers to {s['partners_offered']} partners "
          f"({s['offered_cases']} cases), {n_drafts} drafts")
    print(f"  No match yet      : {s['unmatched_cases']} cases")
    print(f"  Requests in queue : {len(plan['requests'])}")
    print(f"  Claude            : {claude_note}")
    print(f"Wrote approval_desk.html, move_list.csv, morning_report.html, offer_drafts.md, "
          f"decisions.csv in {args.out}")
    return plan


def cmd_sheet(args, today):
    data = load(args.data, args.rules)
    plan = build_plan(data, today, args.horizon, args.ask)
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
    ap.add_argument("--reset", action="store_true", help="overwrite decisions.csv")
    ap.add_argument("--use-claude", action="store_true",
                    help="let Claude read comment boxes and word the drafts (needs ANTHROPIC_API_KEY)")
    args = ap.parse_args(argv)
    today = to_date(args.today) if args.today else dt.date.today()
    if not today:
        sys.exit("--today must look like 2026-12-11")
    if args.command == "plan":
        cmd_plan(args, today)
        return 0
    return cmd_sheet(args, today)


if __name__ == "__main__":
    sys.exit(main())
