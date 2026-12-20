"""interview mode (R6, CONTRACTS.md §8): a private chat that turns one member's answers into a Member (§2).

Event `{ mode: "interview", groupId, memberId }`, invoked async by the API after a join and after each private message.

Who decides what:
  - The LLM only EXTRACTS slot values from the newest reply (prompts.INTERVIEW). validate_slots whitelists them.
  - A deterministic parser (parse_reply) always runs too: it covers quick-reply chips, short answers ("Delhi", "3k",
    "25th") and is the whole interview when Bedrock is down or the call cap is reached.
  - next_question is plain code: fixed slot order, one question at a time, a re-ask when an answer was not understood,
    one budget follow-up when nothing in the (MOCK) timetable fits, a turn cap after which defaults are filled.
  - The agent only writes ChatMessages, INTERVIEW#, MEMBER (on confirm) and, once, META.chatPhase + planning start.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone

import guard
import llm
import prompts
from capture import _weights, parse_json_object
from converge_common import models, store

IST = timezone(timedelta(hours=5, minutes=30))
DAY = 86400
MAX_TURNS = 8
# Free-text first: the welcome asks for everything in the member's own words and every reply is parsed for every slot.
# Only these essentials are followed up if still missing; modes default to any, overnight is raised in the group chat
# when a proposed plan actually puts them on an overnight journey (chat_turn.overnight_heads_up).
ASK_ORDER = ("origin", "budget", "availability")
TIME_OF_DAY_H = {"early morning": 4, "morning": 5, "afternoon": 12, "evening": 16, "night": 20}
DEFAULT_WEIGHTS = {"cost": 34, "time": 33, "comfort": 33}
HISTORY_LIMIT = 30
BUDGET_MIN, BUDGET_MAX = 300, 200_000

CITY_NAMES = {"DEL": "Delhi", "CCU": "Kolkata", "BOM": "Mumbai", "BLR": "Bengaluru", "HYD": "Hyderabad", "MAA": "Chennai"}
CITY_ALIASES = {
    "DEL": ("delhi", "new delhi", "ndls", "del", "dilli", "noida", "gurgaon", "gurugram"),
    "CCU": ("kolkata", "calcutta", "ccu", "howrah"),
    "BOM": ("mumbai", "bombay", "bom", "thane", "navi mumbai"),
    "BLR": ("bengaluru", "bangalore", "blr", "bengalooru"),
    "HYD": ("hyderabad", "hyd", "secunderabad"),
    "MAA": ("chennai", "madras", "maa"),
}
MODE_WORDS = {"flight": ("flight", "flights", "fly", "flying", "plane", "air", "airplane"),
              "train": ("train", "trains", "rail", "railway"),
              "bus": ("bus", "buses", "busses", "volvo")}
RELAX_LABELS = {"noOvernight": "overnight travel", "budget+15%": "a 15% higher budget", "modes+flight": "flying",
                "modes+train": "taking a train", "modes+bus": "taking a bus"}
YES = r"\b(yes|yeah|yep|yup|sure|ok|okay|fine|correct|right|perfect|good|great|confirm(ed)?|haan|ha|done)\b|👍"
NO = r"\b(no|nope|nah|not really|nahi|never)\b"


# ------------------------------------------------------------------ small helpers
def _ist_date(epoch: int) -> date:
    return datetime.fromtimestamp(epoch, IST).date()


def _epoch(d: date, end_of_day: bool = False) -> int:
    e = int(datetime(d.year, d.month, d.day, tzinfo=IST).timestamp())
    return e + DAY - 60 if end_of_day else e


def fmt_day(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, IST).strftime("%a %d %b").replace(" 0", " ")


def fmt_inr(n: int) -> str:
    s = str(int(n))
    if len(s) <= 3:
        return "₹" + s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join(([head] if head else []) + groups + [tail])      # Indian grouping: ₹1,20,000


def trip_window(room: dict) -> tuple[int, int]:
    return int(room.get("tripStartEpoch") or room["arriveFromEpoch"]), int(room.get("tripEndEpoch") or room["arriveToEpoch"])


def _modes_text(modes: list[str]) -> str:
    if not modes or set(modes) == set(models.MODES):
        return "any mode"
    names = {"flight": "flight", "train": "train", "bus": "bus"}
    if len(modes) == 1:
        return f"{names[modes[0]]} only"
    return " or ".join(names[m] for m in modes)


_last_ms = 0


def _next_ms() -> int:
    """Strictly increasing epoch ms inside one container, so messages written in one turn keep their order."""
    global _last_ms
    _last_ms = max(int(time.time() * 1000), _last_ms + 1)
    return _last_ms


def post(group_id: str, channel: str, kind: str, text: str, data: dict | None = None) -> dict:
    ms = _next_ms()
    msg = {"msgId": models.new_msg_id(ms, secrets.token_hex(2)), "ts": ms // 1000, "channel": channel,
           "author": models.AGENT_AUTHOR, "kind": kind, "text": text[:models.CHAT_TEXT_MAX], "data": data}
    store.put(group_id, models.sk_msg(msg["msgId"]), msg, ttl_days=models.TTL_DAYS["MSG"])
    return msg


def private_history(group_id: str, member_id: str) -> list[dict]:
    channel = models.private_channel(member_id)
    msgs = [m for m in store.query(group_id, "MSG#") if m.get("channel") == channel]
    return sorted(msgs, key=lambda m: m["msgId"])[-HISTORY_LIMIT:]


# ------------------------------------------------------------------ deterministic parsing (fallback + chips)
def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.I) is not None


def _is_yes(text: str) -> bool:
    """A yes that isn't negated: "sure" yes, "not sure" / "no, that's not right" no."""
    return _has(YES, text) and not _has(r"\b(not|no|nope|nah|nahi|never|but|except|change)\b|n'?t\b", text)


def parse_origin(text: str) -> str | None:
    t = text.lower()
    best = None
    for code, aliases in CITY_ALIASES.items():
        for a in aliases:
            m = re.search(rf"(?<![a-z]){re.escape(a)}(?![a-z])", t)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), code)
    return best[1] if best else None


_CONDITIONAL = r"\b(if|in case|worst case|otherwise|chalega agar|willing)\b"


def _clause(t: str, pos: int) -> str:
    """The sentence part around position pos (between , . ; ! ?)."""
    a = max(t.rfind(c, 0, pos) for c in ",.;!?")
    ends = [i for i in (t.find(c, pos) for c in ",.;!?") if i != -1]
    return t[a + 1:min(ends) if ends else len(t)]


def parse_modes(text: str, asked: bool) -> list[str] | None:
    t = text.lower()
    mentioned, negated = set(), set()
    for mode, words in MODE_WORDS.items():
        for w in words:
            for m in re.finditer(rf"(?<![a-z]){w}(?![a-z])", t):
                if re.search(_CONDITIONAL, _clause(t, m.start())):
                    continue                     # "if things go badly I can fly" is a relaxation, not a mode
                before = t[max(0, m.start() - 22):m.start()]
                if re.search(r"\b(no|not|never|hate|don'?t|dont|avoid|without|except|can'?t|cannot|won'?t)\b[^,.;]*$", before):
                    negated.add(mode)
                else:
                    mentioned.add(mode)
    if mentioned - negated:
        return [m for m in models.MODES if m in mentioned - negated]
    if negated:
        return [m for m in models.MODES if m not in negated]
    if asked and _has(r"\b(any|anything|all|whatever|doesn'?t matter|no preference|flexible)\b", t):
        return list(models.MODES)
    if _has(r"\b(any|all|every)\s+(\w+\s+)?(modes?|means|kinds?|types?)\s+(of\s+)?(transport|travel)|\bany\s+transport\b", t):
        return list(models.MODES)                # "I'm good with any means of transport" (works outside the modes question)
    return None


def parse_budget(text: str, asked: bool, suggested: int | None) -> int | None:
    t = text.lower().replace(",", "")
    money_cue = _has(r"₹|\brs\.?|\binr\b|rupee|budget|spend|max|upto|up to|\d\s*k\b", t)
    if not (asked or money_cue):
        # free-text opener (R11): "From Hyderabad, any day, 4000" -- a bare 3-6 digit amount in range is the budget,
        # unless it's a year, a time (06:30) or a train / flight number ("train 12780")
        for m in re.finditer(r"(?<![\d:.₹])(\d{3,6})(?![\d:])", t):
            val, before = int(m.group(1)), t[max(0, m.start() - 12):m.start()]
            if val in (2025, 2026, 2027) or re.search(r"(train|flight|no\.?|number|#)\s*$", before):
                continue
            if BUDGET_MIN <= val <= BUDGET_MAX:
                return val
        return None
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(k|thousand)?\b(?!\s*(?:st|nd|rd|th|dec|jan|%))", t):
        val = float(m.group(1)) * (1000 if m.group(2) else 1)
        if BUDGET_MIN <= val <= BUDGET_MAX:
            return int(round(val))
    if asked and suggested and (_is_yes(t) or _has(r"\bsame\b|suggest", t)):
        return int(suggested)
    return None


_MONTHS = {"dec": 12, "december": 12, "jan": 1, "january": 1, "nov": 11, "november": 11}
_DAY_RE = re.compile(r"(?<![\d₹.])(\d{1,2})(?:st|nd|rd|th)?(?:\s*(?:of\s*)?(dec(?:ember)?|jan(?:uary)?|nov(?:ember)?))?"
                     r"(?![\d.,:%]|\s*(?:k\b|am\b|pm\b|hrs?\b|hours?\b|min))", re.I)


def _resolve_day(day: int, month: int | None, room: dict) -> date | None:
    """A day-of-month near the trip window -> a date (tries the trip's start and end months)."""
    lo, hi = trip_window(room)
    start, end = _ist_date(lo) - timedelta(days=5), _ist_date(hi) + timedelta(days=2)
    months = [(start.year if month is None or month >= start.month else end.year, month)] if month else \
        [(_ist_date(lo).year, _ist_date(lo).month), (_ist_date(hi).year, _ist_date(hi).month)]
    for y, mo in months:
        try:
            d = date(y, mo, day)
        except ValueError:
            continue
        if start <= d <= end:
            return d
    return None


def parse_availability(text: str, asked: bool, room: dict) -> dict | None:
    """-> {"earliestDepart"?: epoch, "latestArrive"?: epoch} ({} = any day works) or None (nothing about dates)."""
    t = text.lower()
    if asked and _has(r"\b(any ?day|anytime|any time|flexible|all days|whenever|any date|no constraints?)\b", t):
        return {}
    if _has(r"\b(any ?day|any ?date|anytime|any time|whenever|flexible (on )?dates?|dates? (are|is) flexible)\b", t) \
            and not _DAY_RE.search(t):
        return {}                                          # free-text opener: "any day works" settles dates (R11)
    lo, hi = trip_window(room)
    mid = (lo + hi) / 2
    earliest, latest = [], []
    rng = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s*(?:-|–|to|till|until)\s*(\d{1,2})(?:st|nd|rd|th)?", t)
    spans = []
    if rng and not _has(r"\b(work|busy|office|exam|can'?t|cannot)\b", t[:rng.start()][-30:]):
        d1, d2 = _resolve_day(int(rng.group(1)), None, room), _resolve_day(int(rng.group(2)), None, room)
        if d1 and d2 and d1 <= d2:
            earliest.append(_epoch(d1))
            latest.append(_epoch(d2, end_of_day=True))
            spans.append(rng.span())
    for m in _DAY_RE.finditer(t):
        if any(a <= m.start() < b for a, b in spans):
            continue
        d = _resolve_day(int(m.group(1)), _MONTHS.get((m.group(2) or "").lower()[:3]) if m.group(2) else None, room)
        if not d:
            continue
        before = re.split(r"[,.;]|\bso\b|\bbut\b|\band\b", t[max(0, m.start() - 40):m.start()])[-1]
        after = t[m.end():m.end() + 15]
        if re.search(r"\b(can'?t|cannot|won'?t|not|no)\b[^,.;]{0,20}\bbefore\b", before):
            earliest.append(_epoch(d))                     # "can't leave before the 26th" = earliest the 26th
        elif re.search(r"\b(work|working|office|busy|exam|meeting|can'?t|cannot|not free|not available|unavailable)\b", before):
            if _epoch(d) <= mid:
                earliest.append(_epoch(d + timedelta(days=1)))
        elif re.search(r"\bafter\b", before):
            earliest.append(_epoch(d + timedelta(days=1)))
        elif re.search(r"\bbefore\b", before):
            latest.append(_epoch(d - timedelta(days=1), end_of_day=True))
        elif re.search(r"\b(until|till|til|by|back)\b", before):
            latest.append(_epoch(d, end_of_day=True))
        elif re.search(r"\b(from|leave|leaving|start|starting|depart|go|free|travel\w*|on)\b", before) or \
                re.search(r"\b(onwards|or later|onward)\b", after):
            earliest.append(_epoch(d))
        elif asked:
            earliest.append(_epoch(d))
    if not earliest and not latest:
        return None
    out = {}
    if earliest:
        out["earliestDepart"] = max(earliest)
        tod = next((h for w, h in TIME_OF_DAY_H.items() if re.search(rf"\b{w}\b", t)), None)
        if tod is not None:                                # "the 26th morning" = from 05:00 IST on the 26th
            out["earliestDepart"] += tod * 3600
    if latest:
        out["latestArrive"] = min(latest)
    return out


def parse_no_overnight(text: str, asked: bool) -> bool | None:
    t = text.lower()
    if _has(r"\b(no|not|avoid|hate|don'?t|dont|prefer not|rather not|without)\b[^,.;]{0,20}\b(overnight|night)", t) or \
            _has(r"\b(day ?time only|only day|daytime)\b", t):
        return True
    if _has(r"overnight[^,.;]{0,15}\b(is |are )?(fine|ok|okay|good|works)|\b(fine|ok|okay)\b[^,.;]{0,15}overnight", t):
        return False
    if asked:
        if _has(r"prefer no|^no\b|" + NO, t):
            return True
        if _is_yes(t):
            return False
    return None


def parse_relaxable(text: str, asked: bool, slots: dict) -> list[str] | None:
    t = text.lower()
    conditional = _has(_CONDITIONAL + r"|\bcould\b|\bchalega\b", t)
    if not (asked or conditional):
        return None
    if asked and _has(r"\b(none|nothing|no compromise|none of these)\b|^\s*no\b", t):
        return []
    modes = slots.get("modes") or []
    out = []
    if slots.get("noOvernight") and _has(r"overnight|night", t):
        out.append("noOvernight")
    if _has(r"\bbudget\b[^.;]{0,25}\b(stretch|more|increase|extra|up)\b|stretch|spend more|pay more|15 ?%|more money"
            r"|higher budget", t):
        out.append("budget+15%")
    for mode, words in MODE_WORDS.items():
        if mode not in modes and any(re.search(rf"(?<![a-z]){w}(?![a-z])", t) for w in words):
            out.append(f"modes+{mode}")
    if not out and not asked:
        return None
    return out


def parse_weights(text: str) -> dict | None:
    t = text.lower()
    if _has(r"tight|cheap|budget|save money|kanjoos|low cost", t):
        return {"cost": 60, "time": 20, "comfort": 20}
    if _has(r"fast|quick|short leave|no time|asap", t):
        return {"cost": 20, "time": 60, "comfort": 20}
    if _has(r"comfort|sleep|ac\b|elderly|parents|relax", t):
        return {"cost": 20, "time": 20, "comfort": 60}
    return None


def parse_reply(text: str, asked: str | None, room: dict, slots: dict) -> dict:
    """Deterministic extraction. Returns slot values plus "_answered": slots this reply settled (e.g. availability = {})."""
    out, answered = {}, set()
    origin = parse_origin(text)
    if origin:
        out["origin"] = origin
    modes = parse_modes(text, asked == "modes")
    if modes:
        out["modes"] = modes
    budget = parse_budget(text, asked == "budget", room.get("budgetPerPerson"))
    if budget:
        out["budget"] = budget
    avail = parse_availability(text, asked == "availability", room)
    if avail is not None:
        out.update(avail)
        answered.add("availability")
    nov = parse_no_overnight(text, asked == "noOvernight")
    if nov is not None:
        out["noOvernight"] = nov
    relax = parse_relaxable(text, asked == "relaxable", {**slots, **out})
    if relax is not None:
        out["relaxable"] = relax
        answered.add("relaxable")
    w = parse_weights(text)
    if w:
        out["weights"] = w
    out["_answered"] = answered
    return out


# ------------------------------------------------------------------ LLM extraction (validated)
def _date_epoch(value, end_of_day: bool) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        d = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    return _epoch(d, end_of_day)


def validate_slots(raw, room: dict, slots: dict) -> dict:
    """Whitelist validation of the model's answer (same idea as capture.validate_capture): unknown keys dropped,
    values checked against enums and ranges, dates clamped to the trip window. Returns parse_reply's shape."""
    out, answered = {}, set()
    if not isinstance(raw, dict):
        return {"_answered": answered}
    origin = raw.get("origin")
    if isinstance(origin, str):
        code = origin.strip().upper()
        code = code if code in models.CITY_CODES else parse_origin(origin)
        if code:
            out["origin"] = code
    modes = raw.get("modes")
    if isinstance(modes, list):
        clean = [m for m in models.MODES if m in modes]
        if clean:
            out["modes"] = clean
    budget = raw.get("budget")
    if isinstance(budget, (int, float)) and not isinstance(budget, bool) and BUDGET_MIN <= budget <= BUDGET_MAX:
        out["budget"] = int(budget)
    lo, hi = trip_window(room)
    ed = _date_epoch(raw.get("earliestDepartDate"), False)
    la = _date_epoch(raw.get("latestArriveDate"), True)
    if ed is not None:
        out["earliestDepart"] = min(max(ed, lo - 3 * DAY), hi)
    if la is not None:
        out["latestArrive"] = min(max(la, lo + DAY - 60), hi + DAY - 60)
    if ed is not None or la is not None or raw.get("datesFlexible") is True:
        answered.add("availability")
    if isinstance(raw.get("noOvernight"), bool):
        out["noOvernight"] = raw["noOvernight"]
    relax = raw.get("relaxable")
    if isinstance(relax, list):
        out["relaxable"] = [r for r in dict.fromkeys(relax) if isinstance(r, str) and r in models.RELAXATIONS]
        answered.add("relaxable")
    w = _weights(raw.get("weights"))
    if w:
        out["weights"] = w
    out["_answered"] = answered
    return out


def llm_extract(group_id: str, text: str, asked: str | None, room: dict, slots: dict) -> dict | None:
    """None when the LLM is not used (cap reached, error, unparseable) -> the deterministic parse is all we have."""
    if not guard.allow_call(group_id):
        return None
    lo, hi = trip_window(room)
    context = {"tripStart": _ist_date(lo).isoformat(), "tripEnd": _ist_date(hi).isoformat(), "askedSlot": asked,
               "suggestedBudget": room.get("budgetPerPerson"),
               "known": {k: v for k, v in slots.items() if k in ("origin", "modes", "budget", "noOvernight")}}
    prompt = f"<context>{json.dumps(context)}</context>\n<message>{guard.sanitise_user_text(text)}</message>"
    try:
        raw = parse_json_object(llm.ask("interview", prompts.INTERVIEW, prompt))
    except Exception as exc:                                       # noqa: BLE001 - fall back to the parser
        print(json.dumps({"msg": "interview extract failed", "groupId": group_id, "error": type(exc).__name__}))
        return None
    return validate_slots(raw, room, slots) if raw is not None else None


def extract(group_id: str, text: str, asked: str | None, room: dict, slots: dict) -> tuple[dict, bool]:
    """Parser first, LLM values on top (it reads nuance better), answered-sets united. -> (values, usedFallback)."""
    det = parse_reply(text, asked, room, slots)
    if guard.looks_like_injection(text):
        print(json.dumps({"msg": "possible prompt injection in interview", "groupId": group_id}))
    smart = llm_extract(group_id, text, asked, room, slots)
    if smart is None:
        return det, True
    merged = {**det, **{k: v for k, v in smart.items() if k != "_answered"}}
    merged["_answered"] = det["_answered"] | smart["_answered"]
    return merged, False


def apply(state: dict, values: dict) -> list[str]:
    """Write extracted values into state.slots and settle slots in state.missing. Returns the slots newly settled."""
    slots, settled = state["slots"], []
    for k, v in values.items():
        if k != "_answered":
            slots[k] = v
    done_now = set(values.get("_answered", set()))
    done_now |= {k for k in ("origin", "modes", "budget", "noOvernight") if k in values}
    if slots.get("modes") == ["flight"] and "noOvernight" in state["missing"]:
        slots["noOvernight"] = False                       # flights are never overnight: don't ask
        done_now.add("noOvernight")
    for s in list(state["missing"]):
        if s in done_now:
            state["missing"].remove(s)
            settled.append(s)
    if "relaxable" in slots and slots.get("modes"):       # a relaxation of something already allowed is meaningless
        slots["relaxable"] = [r for r in slots["relaxable"]
                              if not (r.startswith("modes+") and r[6:] in slots["modes"])
                              and not (r == "noOvernight" and not slots.get("noOvernight"))]
    return settled


# ------------------------------------------------------------------ deterministic dialogue policy
def cheapest_price(origin: str, modes: list[str]) -> int | None:
    """Cheapest MOCK option from this city with these modes (data/options.json). None if the data can't be read."""
    try:
        prices = [o["price"] for o in store.load_options() if o.get("origin") == origin and o.get("mode") in modes]
    except Exception:                                              # noqa: BLE001 - a check, never a blocker
        return None
    return min(prices) if prices else None


def question(slot: str, room: dict, slots: dict, retry: bool = False) -> tuple[str, dict]:
    lo, hi = trip_window(room)
    sorry = "Sorry, I didn't catch that. " if retry else ""
    if slot == "origin":
        extra = "For now I can plan from Delhi, Kolkata, Mumbai, Bengaluru, Hyderabad or Chennai. " if retry else ""
        return f"{sorry}{extra}Which city will you start from?", {"slot": slot, "choices": list(CITY_NAMES.values())}
    if slot == "modes":
        return f"{sorry}How would you like to travel? You can pick more than one.", \
            {"slot": slot, "choices": ["Flight", "Train", "Bus", "Any"]}
    if slot == "budget":
        b = room.get("budgetPerPerson")
        hint = f" The room suggests about {fmt_inr(b)}." if b else ""
        return f"{sorry}What's the most you can spend on the journey to Goa?{hint}", \
            {"slot": slot, "choices": [f"{fmt_inr(b)} is fine"] if b else []}
    if slot == "availability":
        return (f"{sorry}Which days can you travel? The trip runs {fmt_day(lo)} – {fmt_day(hi)}. "
                f"Tell me if any day is blocked (e.g. \"I have work on the {_ist_date(lo).day}th\")."), \
            {"slot": slot, "choices": ["Any day works"]}
    if slot == "noOvernight":
        return f"{sorry}Is an overnight journey (sleeping on a train or bus) fine for you?", \
            {"slot": slot, "choices": ["Overnight is fine", "Prefer no overnight"]}
    # relaxable
    options = []
    if slots.get("noOvernight"):
        options.append("Overnight travel")
    options.append("15% higher budget")
    for mode in models.MODES:
        if mode not in (slots.get("modes") or []):
            options.append({"flight": "Flying", "train": "Train", "bus": "Bus"}[mode])
    return (f"{sorry}Last one: if it helps everyone arrive together, would you be okay with any of these?"), \
        {"slot": "relaxable", "choices": options + ["None of these"]}


def _asked_before(history: list[dict], slot: str) -> int:
    return sum(1 for m in history if m.get("author") == models.AGENT_AUTHOR and m.get("kind") == "question"
               and (m.get("data") or {}).get("slot") == slot)


def next_step(state: dict, room: dict, history: list[dict], asked: str | None, settled: list[str]) -> tuple[str, str, dict | None]:
    """-> (kind, text, data) for the next agent message. Deterministic; the LLM has no say here."""
    slots = state["slots"]
    # one budget follow-up when nothing in the timetable fits (asked at most twice in total)
    if "budget" in settled and slots.get("origin") and slots.get("modes") and _asked_before(history, "budget") < 2:
        cheapest = cheapest_price(slots["origin"], slots["modes"])
        if cheapest and slots["budget"] < cheapest:
            state["missing"].insert(0, "budget")
            return "question", (f"Heads-up: the cheapest {_modes_text(slots['modes']).replace(' only', '')} from "
                                f"{CITY_NAMES[slots['origin']]} in our (mock) timetable is {fmt_inr(cheapest)}, above "
                                f"{fmt_inr(slots['budget'])}. Could you go up to {fmt_inr(cheapest)}?"), \
                {"slot": "budget", "choices": [f"{fmt_inr(cheapest)} is ok", f"Keep {fmt_inr(slots['budget'])}"]}
    if state["turns"] >= MAX_TURNS and any(s != "origin" for s in state["missing"]):
        fill_defaults(state, room)
    if not state["missing"]:
        slots.setdefault("modes", list(models.MODES))       # not mentioned = any mode (not asked any more)
    if state["missing"]:
        slot = state["missing"][0]
        text, data = question(slot, room, slots, retry=(asked == slot))
        return "question", text, data
    return "summary", summary_text(slots, room), {"member": None, "choices": ["Looks right", "Change something"]}


def fill_defaults(state: dict, room: dict) -> None:
    s = state["slots"]
    s.setdefault("modes", list(models.MODES))
    if room.get("budgetPerPerson"):
        s.setdefault("budget", int(room["budgetPerPerson"]))
    s.setdefault("relaxable", [])
    state["missing"] = [m for m in state["missing"] if m == "origin" or (m == "budget" and "budget" not in s)]


def summary_text(slots: dict, room: dict) -> str:
    parts = [f"from {CITY_NAMES.get(slots.get('origin'), slots.get('origin'))}", _modes_text(slots.get("modes") or []),
             f"up to {fmt_inr(slots['budget'])}" if slots.get("budget") else "budget not set"]
    if slots.get("earliestDepart"):
        parts.append(f"leaving {fmt_day(slots['earliestDepart'])} or later")
    if slots.get("latestArrive"):
        parts.append(f"arriving by {fmt_day(slots['latestArrive'])}")
    if not slots.get("earliestDepart") and not slots.get("latestArrive"):
        parts.append("any day works")
    if "noOvernight" in slots:                              # only if they said so; otherwise it comes up in the group chat
        parts.append("no overnight travel" if slots["noOvernight"] else "overnight is fine")
    relax = [RELAX_LABELS[r] for r in slots.get("relaxable") or []]
    tail = f" If it helps the group you'd accept {' or '.join(relax)}." if relax else ""
    return "Here's what I understood: " + ", ".join(parts) + "." + tail


def build_member(member: dict, slots: dict, room: dict) -> dict:
    """The exact §2 Member shape (+ userSub/email kept from the join item)."""
    hard = {"modes": slots.get("modes") or list(models.MODES), "noOvernight": bool(slots.get("noOvernight"))}
    for k in ("earliestDepart", "latestArrive"):
        if slots.get(k):
            hard[k] = int(slots[k])
    out = {"memberId": member["memberId"], "name": member["name"], "origin": slots["origin"],
           "budget": int(slots.get("budget") or room.get("budgetPerPerson") or 0), "hard": hard,
           "soft": {"weights": slots.get("weights") or dict(DEFAULT_WEIGHTS)},
           "relaxable": list(slots.get("relaxable") or []), "status": "SUBMITTED", "version": store.now()}
    for k in ("email", "userSub"):
        if member.get(k):
            out[k] = member[k]
    return out


# ------------------------------------------------------------------ welcome + group transition
def welcome_text(room: dict, member: dict) -> str:
    lo, hi = trip_window(room)
    budget = f", about {fmt_inr(room['budgetPerPerson'])} each" if room.get("budgetPerPerson") else ""
    trip = f"Goa, {fmt_day(lo)} – {fmt_day(hi)}{budget}"
    if member.get("userSub") and member.get("userSub") == room.get("organiserSub"):
        opening = f"Hi {member['name']}! Your room '{room['name']}' is ready (code {room.get('roomCode', '')}): {trip}."
    else:
        opening = f"Hi {member['name']}! {room.get('organiserName', 'Your friend')} created '{room['name']}': {trip}."
    return (opening + " Tell me in your own words how you'd like to travel: where you're starting from, when you can "
            "leave, how you'd like to go and your budget. For example: \"From Hyderabad, train on the 26th morning, up to "
            "₹3,000.\" I'll only ask about anything important you leave out.")


def planning_arn() -> str:
    arn = os.environ.get("PLANNING_SM_ARN")
    if arn:
        return arn
    import boto3
    return boto3.client("ssm").get_parameter(Name=os.environ["PLANNING_SM_ARN_PARAM"])["Parameter"]["Value"]


def start_planning(group_id: str) -> str:
    import boto3
    run_id = f"{group_id}-{store.now()}"
    boto3.client("stepfunctions").start_execution(stateMachineArn=planning_arn(), name=run_id,
                                                  input=json.dumps({"groupId": group_id, "runId": run_id}))
    return run_id


def group_summary(members: list[dict]) -> tuple[str, dict]:
    entries, lines = [], []
    for m in sorted(members, key=lambda x: x["name"].lower()):
        e = {"memberId": m["memberId"], "name": m["name"], "origin": m["origin"], "modes": m["hard"]["modes"],
             "budget": int(m["budget"]), "noOvernight": bool(m["hard"].get("noOvernight"))}
        line = f"{m['name']}: {CITY_NAMES.get(m['origin'], m['origin'])}, {_modes_text(e['modes'])}, {fmt_inr(e['budget'])}"
        for k, label in (("earliestDepart", "from"), ("latestArrive", "arriving by")):
            if m["hard"].get(k):
                e[k] = int(m["hard"][k])
                line += f", {label} {fmt_day(e[k])}"
        if e["noOvernight"]:
            line += ", no overnight"
        entries.append(e)
        lines.append(line)
    return ". ".join(lines) + ".", {"members": entries}


def maybe_open_group_chat(group_id: str, room: dict) -> bool:
    """When every member is SUBMITTED (and there are at least 2): INTERVIEW -> GROUP_CHAT exactly once (conditional
    write), post the group summary and start planning. Returns True only for the call that made the transition."""
    members = store.query(group_id, "MEMBER#")
    if len(members) < models.MIN_MEMBERS_TO_PLAN or any(m.get("status") != "SUBMITTED" for m in members):
        return False
    from botocore.exceptions import ClientError
    try:
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.META},
            UpdateExpression="SET chatPhase = :gc, #s = :planning",
            ConditionExpression="chatPhase = :iv",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":gc": "GROUP_CHAT", ":iv": "INTERVIEW", ":planning": "PLANNING"})
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    text, data = group_summary(members)
    post(group_id, "group", "system", "Everyone has shared their preferences. Here's the group:")
    post(group_id, "group", "summary", text, data)
    try:
        start_planning(group_id)
        post(group_id, "group", "system", "I'm now looking for travel plans that get everyone to Goa together…")
    except Exception as exc:                                       # noqa: BLE001
        print(json.dumps({"level": "ERROR", "msg": "planning start failed", "groupId": group_id,
                          "error": type(exc).__name__}))
        store.table().update_item(Key={"PK": store.pk(group_id), "SK": models.SK.META},
                                  UpdateExpression="SET #s = :f, lastError = :e",
                                  ExpressionAttributeNames={"#s": "status"},
                                  ExpressionAttributeValues={":f": "PLANNING_FAILED", ":e": "planning could not start"})
        post(group_id, "group", "system", "I couldn't start planning just now. Please try again in a minute.")
    return True


# ------------------------------------------------------------------ mode entry
def new_state() -> dict:
    return {"slots": {}, "missing": list(ASK_ORDER), "done": False, "turns": 0, "lastAnsweredMsgId": None}


def save_state(group_id: str, member_id: str, state: dict, expected_turns: int | None) -> bool:
    """Optimistic write (async events can repeat or run in parallel): the welcome only if no state exists yet,
    an answer only if `turns` is still what we read. False = another run got there first -> post nothing."""
    from botocore.exceptions import ClientError
    kwargs = {"Item": {"PK": store.pk(group_id), "SK": models.sk_interview(member_id), **store.to_ddb(state)}}
    if expected_turns is None:
        kwargs["ConditionExpression"] = "attribute_not_exists(SK)"
    else:
        kwargs.update(ConditionExpression="turns = :t", ExpressionAttributeValues={":t": int(expected_turns)})
    try:
        store.table().put_item(**kwargs)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def interview(event) -> dict:
    gid, mid = event.get("groupId", ""), event.get("memberId", "")
    room = store.get(gid, models.SK.META)
    member = store.get(gid, models.SK.member(mid))
    if not room or not member or room.get("chatPhase") != "INTERVIEW":
        return {"ok": False, "reason": "not interviewing"}
    state = store.get(gid, models.sk_interview(mid)) or new_state()
    if state.get("done"):
        return {"ok": True, "reason": "already submitted"}
    history = private_history(gid, mid)
    channel = models.private_channel(mid)
    prev = state.get("lastAnsweredMsgId")

    agent_msgs = [m for m in history if m.get("author") == models.AGENT_AUTHOR]
    if not agent_msgs:                                             # first contact: welcome + first question
        if not save_state(gid, mid, state, None):
            return {"ok": True, "reason": "duplicate welcome"}
        post(gid, channel, "welcome", welcome_text(room, member))     # an open prompt: the first reply is free text
        return {"ok": True, "posted": 1}

    unanswered = [m for m in history if m.get("author") == mid and (prev is None or m["msgId"] > prev)]
    if not unanswered:
        return {"ok": True, "reason": "nothing new"}
    text = " ".join(m["text"] for m in unanswered)
    last_agent = agent_msgs[-1]
    asked = (last_agent.get("data") or {}).get("slot") if last_agent.get("kind") == "question" else None
    read_turns = int(state["turns"])
    state["turns"] = read_turns + 1
    state["lastAnsweredMsgId"] = unanswered[-1]["msgId"]
    out = []                                                       # (kind, text, data) to post after the save

    if last_agent.get("kind") == "summary" and not state["missing"]:
        if _has(r"change|edit|wrong|not right|fix", text) and not _has(r"looks right", text):
            out.append(("text", "Sure, what should I change? For example \"budget 4000\" or \"I can fly too\".", None))
        elif _has(r"looks right", text) or _is_yes(text):
            state["done"] = True
        else:
            values, _ = extract(gid, text, None, room, state["slots"])
            apply(state, values)
            out.append(next_step(state, room, history, None, []))
    elif last_agent.get("kind") == "text" and not state["missing"]:  # answer to "what should I change?"
        values, _ = extract(gid, text, None, room, state["slots"])
        apply(state, values)
        out.append(next_step(state, room, history, None, []))
    else:
        values, _ = extract(gid, text, asked, room, state["slots"])
        settled = apply(state, values)
        out.append(next_step(state, room, history, asked if asked not in settled else None, settled))

    if not save_state(gid, mid, state, read_turns):
        return {"ok": True, "reason": "answered by a parallel run"}
    if state["done"]:
        submitted = build_member(member, state["slots"], room)
        store.put(gid, models.SK.member(mid), submitted)
        import routes                                             # lazy: routes imports this module
        routes.post_route_card(gid, submitted, room)              # what really runs from their city in their dates
        opened = maybe_open_group_chat(gid, room)
        if opened:
            tail = " Everyone's in, so let's continue in the group chat."
        else:
            waiting = [m["name"] for m in store.query(gid, "MEMBER#") if m.get("status") != "SUBMITTED"]
            tail = (f" Waiting for {', '.join(waiting)} to finish." if waiting
                    else f" Share the room code {room.get('roomCode', '')} so friends can join.")
        post(gid, channel, "system", "Thanks, you're all set!" + tail)
        return {"ok": True, "submitted": True, "groupChat": opened}
    for kind, msg_text, data in out:
        if kind == "summary":
            data = {"member": build_member(member, state["slots"], room) if state["slots"].get("origin") else None,
                    "choices": ["Looks right", "Change something"]}
        post(gid, channel, kind, msg_text, data)
    return {"ok": True, "posted": len(out)}
