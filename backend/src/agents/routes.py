"""Route card: right after a member finishes the interview, show them (privately) what actually runs from their city to
Goa in their dates, grouped by mode, from the same option data the planner uses.

Pure formatting over store.load_options(): no LLM, every line is a real option (trains: real timetables from
datameet/railways with estimated fares; flights and buses: realistic mock data, and the card says so).
"""
from __future__ import annotations

import re

import interview
from converge_common import models, store

PER_MODE = 2                       # lines per mode; the rest is summarised as "+N more"
MODE_ICON = {"flight": "✈️", "train": "🚆", "bus": "🚌"}
MODE_PLURAL = {"flight": "flights", "train": "trains", "bus": "buses"}
SOURCE_NOTE = "Trains: real timetables (datameet), estimated fares. Flights and buses: realistic mock data."
_TRAIN_ID = re.compile(r"-train-\d+-(\w+)-(\w+)$")       # "<city>-train-<day>-<number>-<class>"


def _dur(sec: int) -> str:
    h, m = divmod(int(sec) // 60, 60)
    return f"{h} h {m:02d} m" if m else f"{h} h"


def _hhmm(epoch: int) -> str:
    return interview.datetime.fromtimestamp(int(epoch), interview.IST).strftime("%H:%M")


def options_for(member: dict, room: dict, options: list[dict]) -> list[dict]:
    """Options from the member's city that arrive in the room window and respect their dates (all modes, any price)."""
    hard = member.get("hard") or {}
    lo, hi = room.get("arriveFromEpoch"), room.get("arriveToEpoch")
    out = []
    for o in options:
        if o["origin"] != member.get("origin") or o.get("seatsLeft", 1) <= 0:
            continue
        if lo and o["arrive"] < lo or hi and o["arrive"] > hi:
            continue
        if hard.get("earliestDepart") and o["depart"] < int(hard["earliestDepart"]):
            continue
        if hard.get("latestArrive") and o["arrive"] > int(hard["latestArrive"]):
            continue
        out.append(o)
    return out


def _notes(o: dict, member: dict) -> list[str]:
    hard = member.get("hard") or {}
    notes = []
    if hard.get("modes") and o["mode"] not in hard["modes"]:
        notes.append("not in your modes")
    if o["price"] > int(member.get("budget") or 0):
        notes.append(f"{interview.fmt_inr(int(o['price']) - int(member['budget']))} over budget")
    if o.get("overnight") and hard.get("noOvernight"):
        notes.append("overnight")
    return notes


def _line(o: dict, member: dict) -> str:
    name = o["mode"].capitalize()
    m = _TRAIN_ID.search(o.get("optionId", ""))
    if o["mode"] == "train" and m:
        name = f"Train {m.group(1)} ({m.group(2)})"
    notes = _notes(o, member)
    to = f" to {o['arrivalPoint']}" if o.get("arrivalPoint") else ""
    return (f"{MODE_ICON.get(o['mode'], '')} {name}: {interview.fmt_day(o['depart'])} {_hhmm(o['depart'])} → "
            f"{interview.fmt_day(o['arrive'])} {_hhmm(o['arrive'])} ({_dur(o['duration'])}), "
            f"{interview.fmt_inr(o['price'])}{to}" + (f"  ⚠ {', '.join(notes)}" if notes else ""))


def route_card(member: dict, room: dict, options: list[dict]) -> str:
    """The private message text (fits CHAT_TEXT_MAX)."""
    city = interview.CITY_NAMES.get(member.get("origin"), member.get("origin"))
    mine = options_for(member, room, options)
    head = f"Here's what runs from {city} to Goa in your dates:"
    if not mine:
        return f"{head}\nNothing I know of arrives in the trip window. Try earlier dates or ask the group to widen it.\n{SOURCE_NOTE}"
    lines = [head]
    for mode in models.MODES:
        opts = [o for o in mine if o["mode"] == mode]
        if not opts:
            lines.append(f"{MODE_ICON.get(mode, '')} No {MODE_PLURAL[mode]} from {city}.")
            continue
        # what suits them first: no warnings, then cheaper, then shorter
        opts.sort(key=lambda o: (len(_notes(o, member)), o["price"], o["duration"]))
        lines += [_line(o, member) for o in opts[:PER_MODE]]
        if len(opts) > PER_MODE:
            lines.append(f"   +{len(opts) - PER_MODE} more {MODE_PLURAL[mode]}")
    lines.append(f"I'll use these to plan with everyone. {SOURCE_NOTE}")
    text = "\n".join(lines)
    while len(text) > models.CHAT_TEXT_MAX and len(lines) > 3:   # trim the longest option lines if it ever overflows
        lines.pop(-2)
        text = "\n".join(lines)
    return text[:models.CHAT_TEXT_MAX]


def post_route_card(group_id: str, member: dict, room: dict) -> bool:
    """Post the card in the member's private chat; any failure (e.g. options not seeded) is logged and skipped."""
    try:
        text = route_card(member, room, store.load_options())
    except Exception as exc:                                        # noqa: BLE001
        print({"msg": "route card skipped", "groupId": group_id, "error": type(exc).__name__})
        return False
    interview.post(group_id, models.private_channel(member["memberId"]), "text", text)
    return True
