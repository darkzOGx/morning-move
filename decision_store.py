"""Shared replies and approvals for the approval desk, so several staff can work at once.

One record per offer, kept under the plan key "<iso date>-<fingerprint>" (the page's KEY
without its "morning-move-" prefix):

    {"reply": "YES 8", "approved": false, "rev": 3, "at": "2026-12-11T14:02:11Z", "by": "MB"}

`rev` goes up by one on every accepted write. A write names the `base_rev` it was made from;
if the stored record has moved on, the write is refused with the current record (409), so two
people can never overwrite each other without seeing it. A write that repeats the stored value
is accepted unchanged, so a retry is harmless. Every write is checked against the offer with
the same reply rules as the page (morning_move.judge_reply).

Backends:
    MemoryStore     tests
    FileStore       the local helper (ask_claude.py): a JSON file beside the page
    RedisRestStore  the hosted desk: a hosted Redis over its REST API (Upstash, or Vercel KV)
                    reached with urllib, set by UPSTASH_REDIS_REST_URL and
                    UPSTASH_REDIS_REST_TOKEN (or KV_REST_API_URL and KV_REST_API_TOKEN)

Records hold offer IDs, validated replies and staff initials only: never partner names.
"""
import datetime as dt
import json
import os
import re
import threading
import urllib.error
import urllib.request

import morning_move as mm

MAX_BODY = 2_000            # bytes accepted for one write
KEEP_SECONDS = 14 * 86400   # the hosted store forgets a plan this long after its last write


class Refused(Exception):
    """A write the server will not accept. `code` is the HTTP status to answer with."""

    def __init__(self, code, reason, record=None):
        super().__init__(reason)
        self.code, self.reason, self.record = code, reason, record


# ---------------------------------------------------------------- the plan the page shows
def catalog(desk_html):
    """Plan key and offers (cases, can split) from the DATA blob of the approval page."""
    match = re.search(r"^const (?:DATA|EMBEDDED) = (\{.*\});\s*$", desk_html, re.M)
    if not match:
        raise RuntimeError("The approval page has no plan data. Run the plan step again.")
    data = json.loads(match.group(1))
    offers = {o["id"]: {"cases": o["cases"], "can_split": bool(p["canSplit"])}
              for p in data["pallets"] for o in p["offers"]}
    return {"plan": f"{data['iso']}-{data['fingerprint']}", "offers": offers}


def clean_reply(text):
    return " ".join(str(text or "").split()).upper()


def clean_initials(text):
    return re.sub(r"[^A-Z]", "", str(text or "").upper())[:4]


def now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_write(cat, body):
    """Validate one write against the deployed plan. Returns (offer_id, record, base_rev)."""
    if not isinstance(body, dict):
        raise Refused(400, "Send a JSON object.")
    if body.get("plan") != cat["plan"]:
        raise Refused(410, "This page is for a different morning plan. Reload the page.")
    offer_id = body.get("offer_id")
    offer = cat["offers"].get(offer_id) if isinstance(offer_id, str) else None
    if offer is None:
        raise Refused(422, "That offer is not in this morning’s plan.")
    base_rev = body.get("base_rev", 0)
    if not isinstance(base_rev, int) or isinstance(base_rev, bool) or base_rev < 0:
        raise Refused(400, "base_rev must be a whole number.")
    approved = body.get("approved", False)
    if not isinstance(approved, bool):
        raise Refused(400, "approved must be true or false.")
    reply = clean_reply(body.get("reply"))
    try:
        state, _ = mm.judge_reply(reply, offer["cases"], offer["can_split"])
    except ValueError as e:
        raise Refused(422, str(e)[:1].upper() + str(e)[1:] + ".")
    if approved and state != "accepted":
        raise Refused(422, "Only an accepted reply can be approved for the pull sheet.")
    record = {"reply": reply, "approved": approved, "at": now_iso(), "by": clean_initials(body.get("by"))}
    return offer_id, record, base_rev


def same_value(a, b):
    return a is not None and a.get("reply", "") == b["reply"] and bool(a.get("approved")) == b["approved"]


# ---------------------------------------------------------------- backends
class MemoryStore:
    """Compare-and-set under one lock. Also the base for FileStore."""

    def __init__(self):
        self.lock = threading.Lock()
        self.plans = {}

    def _load(self):
        return self.plans

    def _save(self, plans):
        self.plans = plans

    def get_all(self, plan):
        with self.lock:
            return {k: dict(v) for k, v in self._load().get(plan, {}).items()}

    def put(self, plan, offer_id, record, base_rev):
        """Returns (True, new record) or (False, current record or None)."""
        with self.lock:
            plans = self._load()
            current = plans.get(plan, {}).get(offer_id)
            if same_value(current, record):
                return True, dict(current)
            if (current or {}).get("rev", 0) != base_rev:
                return False, dict(current) if current else None
            new = dict(record, rev=base_rev + 1)
            plans.setdefault(plan, {})[offer_id] = new
            self._save(plans)
            return True, dict(new)

    def clear(self, plan, by=""):
        """Blank every recorded reply. Revisions keep going up so stale writes still conflict."""
        with self.lock:
            plans = self._load()
            stamp = now_iso()
            for offer_id, current in plans.get(plan, {}).items():
                if current.get("reply") or current.get("approved"):
                    plans[plan][offer_id] = {"reply": "", "approved": False, "at": stamp,
                                             "by": by, "rev": current.get("rev", 0) + 1}
            self._save(plans)
            return {k: dict(v) for k, v in plans.get(plan, {}).items()}


class FileStore(MemoryStore):
    """MemoryStore kept in a JSON file, so restarting the local helper loses nothing."""

    def __init__(self, path):
        super().__init__()
        self.path = path

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                plans = json.load(f)
            return plans if isinstance(plans, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, plans):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(plans, f, separators=(",", ":"))
        os.replace(tmp, self.path)


# Each offer uses three hash fields: <id> (record without rev), <id>#rev, <id>#sig (reply|approved).
# Keeping rev and sig in their own fields means the scripts need no JSON library.
_PUT = """
local key, id, base, sig, rec = KEYS[1], ARGV[1], tonumber(ARGV[2]), ARGV[3], ARGV[4]
local rev = tonumber(redis.call('HGET', key, id .. '#rev') or '0')
if rev > 0 and redis.call('HGET', key, id .. '#sig') == sig then
  return {'same', redis.call('HGET', key, id), rev}
end
if rev ~= base then
  return {'conflict', redis.call('HGET', key, id) or '', rev}
end
rev = rev + 1
redis.call('HSET', key, id, rec, id .. '#rev', rev, id .. '#sig', sig)
redis.call('EXPIRE', key, tonumber(ARGV[5]))
return {'ok', rec, rev}
"""

_CLEAR = """
local key, blank, rec = KEYS[1], ARGV[1], ARGV[2]
local all = redis.call('HGETALL', key)
for i = 1, #all, 2 do
  local field = all[i]
  if string.sub(field, -4) == '#sig' and all[i + 1] ~= blank then
    local id = string.sub(field, 1, -5)
    redis.call('HSET', key, id, rec, field, blank)
    redis.call('HINCRBY', key, id .. '#rev', 1)
  end
end
if #all > 0 then redis.call('EXPIRE', key, tonumber(ARGV[3])) end
return redis.call('HGETALL', key)
"""


def _sig(record):
    return f"{record['reply']}|{'true' if record['approved'] else 'false'}"


class RedisRestStore:
    def __init__(self, url, token, timeout=4):   # two tries stay inside the page's 10 second wait
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    @staticmethod
    def key(plan):
        return f"morning-move:decisions:{plan}"

    def command(self, *args):
        """One command. A dropped or slow connection is tried once more: every command here is
        safe to repeat (a repeated write of the same value is accepted unchanged)."""
        data = json.dumps([str(a) for a in args]).encode("utf-8")
        for attempt in (1, 2):
            req = urllib.request.Request(
                self.url, data=data, method="POST",
                headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    answer = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                with e:
                    try:
                        answer = json.loads(e.read() or b"{}")
                    except ValueError:
                        answer = {}
                if e.code < 500 or attempt == 2:
                    answer.setdefault("error", f"HTTP {e.code}")
                    break
            except (OSError, ValueError):
                if attempt == 2:
                    raise RuntimeError("The shared store did not answer.")
        if not isinstance(answer, dict) or "error" in answer:
            raise RuntimeError("Shared store refused the request.")
        return answer.get("result")

    @staticmethod
    def _records(flat):
        fields = dict(zip(flat[::2], flat[1::2]))
        out = {}
        for field, value in fields.items():
            if "#" in field:
                continue
            out[field] = dict(json.loads(value), rev=int(fields.get(field + "#rev", 0)))
        return out

    def get_all(self, plan):
        return self._records(self.command("HGETALL", self.key(plan)) or [])

    def put(self, plan, offer_id, record, base_rev):
        rec = json.dumps({k: record[k] for k in ("reply", "approved", "at", "by")}, separators=(",", ":"))
        status, stored, rev = self.command("EVAL", _PUT, 1, self.key(plan), offer_id, base_rev,
                                           _sig(record), rec, KEEP_SECONDS)
        current = dict(json.loads(stored), rev=int(rev)) if stored else None
        return status != "conflict", current

    def clear(self, plan, by=""):
        blank = {"reply": "", "approved": False, "at": now_iso(), "by": by}
        flat = self.command("EVAL", _CLEAR, 1, self.key(plan), _sig(blank),
                            json.dumps(blank, separators=(",", ":")), KEEP_SECONDS)
        return self._records(flat or [])


def from_env():
    """The hosted store, or None when it is not set up (the page then stays in local mode)."""
    url = os.environ.get("UPSTASH_REDIS_REST_URL") or os.environ.get("KV_REST_API_URL")
    token = os.environ.get("UPSTASH_REDIS_REST_TOKEN") or os.environ.get("KV_REST_API_TOKEN")
    return RedisRestStore(url, token) if url and token else None


# ---------------------------------------------------------------- request handling
# Both servers call these and send back (status, JSON body).
def handle_get(store, cat, plan):
    if store is None:
        return 404, {"error": "Shared decisions are not set up on this site."}
    if plan != cat["plan"]:
        return 410, {"error": "This page is for a different morning plan. Reload the page."}
    return 200, {"plan": plan, "decisions": store.get_all(plan)}


def handle_post(store, cat, raw):
    if store is None:
        return 404, {"error": "Shared decisions are not set up on this site."}
    try:
        offer_id, record, base_rev = check_write(cat, json.loads(raw))
    except ValueError:
        return 400, {"error": "Could not read that change."}
    except Refused as e:
        return e.code, {"error": e.reason}
    saved, current = store.put(cat["plan"], offer_id, record, base_rev)
    if saved:
        return 200, {"offer_id": offer_id, "record": current}
    return 409, {"offer_id": offer_id, "record": current or {"reply": "", "approved": False, "rev": 0},
                 "error": "Someone else changed this offer first."}


def handle_reset(store, cat, raw):
    if store is None:
        return 404, {"error": "Shared decisions are not set up on this site."}
    try:
        body = json.loads(raw)
    except ValueError:
        return 400, {"error": "Could not read that request."}
    if not isinstance(body, dict) or body.get("plan") != cat["plan"]:
        return 410, {"error": "This page is for a different morning plan. Reload the page."}
    return 200, {"plan": cat["plan"], "decisions": store.clear(cat["plan"], clean_initials(body.get("by")))}
