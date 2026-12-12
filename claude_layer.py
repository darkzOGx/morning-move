"""Optional Claude layer for Morning Move (python morning_move.py plan --use-claude).

Claude does two language jobs and nothing else:
  1. reads partner comment-box text (English or Spanish) into a plain-English note for staff
  2. words the offer drafts, adding a Spanish copy for partners who write in Spanish

It never ranks, matches, counts or decides. Every number in a draft is checked against the
fixed template afterwards; if any number differs, the template is used instead.

What is sent to Claude: partner IDs, order numbers, comment-box text, item names, case counts
and dates. No names, no contact details. Needs `pip install anthropic` and the
ANTHROPIC_API_KEY environment variable. Never put a key in a file.
"""
import json
import re

MODEL = "claude-opus-5-5"
SPANISH = re.compile(r"\b(leche|gracias|galones|tienen|por favor|seis|cajas|necesitamos|pan)\b", re.I)

COMMENT_SCHEMA = {
    "type": "object",
    "properties": {"readings": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "order_no": {"type": "string"},
            "language": {"type": "string"},
            "plain_english": {"type": "string"},
            "restriction": {"type": "string"},
        },
        "required": ["order_no", "language", "plain_english", "restriction"],
        "additionalProperties": False,
    }}},
    "required": ["readings"],
    "additionalProperties": False,
}

DRAFT_SCHEMA = {
    "type": "object",
    "properties": {"drafts": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "partner_id": {"type": "string"},
            "english": {"type": "string"},
            "spanish": {"type": "string"},
        },
        "required": ["partner_id", "english", "spanish"],
        "additionalProperties": False,
    }}},
    "required": ["drafts"],
    "additionalProperties": False,
}

COMMENT_SYSTEM = """You help food bank staff read the free-text comment box on partner agency orders.
For each comment, write one short plain-English note saying what the partner is asking for.
Copy every quantity and unit exactly as the partner wrote it: "6 gallons" stays "6 gallons".
Never convert units, never turn gallons or boxes into cases, and never guess a quantity that is not written.
If the comment states a limit, such as no freezer space, put it in "restriction"; otherwise leave it empty.
"language" is the language the partner wrote in. Staff decide what to do with each request; you only read it."""

DRAFT_SYSTEM = """You polish short messages a food bank staff member will review and send to a partner agency.
Each message offers short-dated food the partner may accept or decline.
Keep it plain, warm and brief. Volunteers read these on a phone.
Rules that must hold for every draft:
- Keep every numbered item line and every reply line exactly as given, character for character.
- Do not add, remove or change any number, quantity, weight, date, order number or partner ID.
- Do not promise anything, and do not say anything about food safety or quality.
- Keep the "Handoff:" and "Subject:" lines.
- Keep the line starting "Please answer" exactly as given.
"english" is the polished English message. When "wants_spanish" is true, "spanish" is the same message in
Spanish with identical numbers, keeping the reply words YES and PASS in English so staff can read replies;
otherwise "spanish" is an empty string."""


def ask(system, payload, schema):
    """One Claude call that returns JSON matching the schema."""
    import anthropic  # imported here so the core tool runs without the package

    response = anthropic.Anthropic().messages.create(
        model=MODEL,
        max_tokens=16000,
        system=system,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
    )
    if response.stop_reason != "end_turn":
        raise RuntimeError(f"Claude stopped early ({response.stop_reason})")
    return json.loads(next(b.text for b in response.content if b.type == "text"))


def numbers(text):
    return sorted(re.findall(r"\d+", text))


def read_comments(requests, ask=ask):
    """Return {order_no: note}. The note keeps the partner's own quantities and units."""
    if not requests:
        return {}
    payload = {"comments": [{"order_no": r["order_no"], "comment": r["comment"]} for r in requests]}
    originals = {r["order_no"]: r["comment"] for r in requests}
    notes = {}
    for item in ask(COMMENT_SYSTEM, payload, COMMENT_SCHEMA)["readings"]:
        original = originals.get(item["order_no"])
        note = item["plain_english"].strip()
        if original is None or not note:
            continue
        if not set(numbers(note)) <= set(numbers(original)):
            continue  # a number appeared that the partner never wrote: drop the note
        if item["restriction"].strip():
            note += f" Limit noted: {item['restriction'].strip()}"
        if item["language"].strip().lower() not in ("english", "en", ""):
            note += f" (written in {item['language'].strip()})"
        notes[item["order_no"]] = note
    return notes


def spanish_partners(orders):
    return {o["partner_id"] for o in orders if SPANISH.search(o.get("comment_box", ""))}


def phrase_drafts(templates, wants_spanish, ask=ask):
    """Return {partner_id: text}. Any draft whose numbers changed keeps the fixed template."""
    payload = {"drafts": [{"partner_id": pid, "wants_spanish": pid in wants_spanish, "draft": text}
                          for pid, text in sorted(templates.items())]}
    out = dict(templates)
    for item in ask(DRAFT_SYSTEM, payload, DRAFT_SCHEMA)["drafts"]:
        template = templates.get(item["partner_id"])
        if template is None:
            continue
        english, spanish = item["english"].strip(), item["spanish"].strip()
        fixed_lines = [l.strip() for l in template.splitlines() if re.match(r"\s*\d+[. ]|Please answer ", l)]
        if numbers(english) != numbers(template) or any(l not in english for l in fixed_lines):
            continue
        text = english
        if item["partner_id"] in wants_spanish and spanish and numbers(spanish) == numbers(template):
            text += "\n\n--- Español ---\n\n" + spanish
        out[item["partner_id"]] = text + "\n"
    return out
