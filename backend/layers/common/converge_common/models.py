"""Converge contracts v2 (Python mirror of shared/contracts/CONTRACTS.md).
Shipped to every Lambda through the CommonLayer. Do not edit without a contracts/* PR."""
from __future__ import annotations

from typing import Literal, NotRequired, Optional, TypedDict

CityCode = Literal["DEL", "CCU", "BOM", "BLR", "HYD", "MAA"]
Mode = Literal["flight", "train", "bus"]
Relaxation = Literal["noOvernight", "budget+15%", "modes+flight", "modes+bus", "modes+train"]
# C3: what a deal may ask for = the declared relaxations + date shifts and a bigger budget step
DealConcession = Literal["noOvernight", "budget+15%", "modes+flight", "modes+bus", "modes+train", "budget+30%", "dates-1d", "dates-2d", "later+1d", "later+2d"]
GroupStatus = Literal["COLLECTING", "PLANNING", "PLANS_READY", "STALE_PLANS", "PLANNING_FAILED", "LOCKED", "TRAVELLING", "ARRIVED"]
MemberStatus = Literal["SUBMITTED", "NEEDS_INFO", "INTERVIEWING"]   # INTERVIEWING: v2 rooms only
PlanLabel = Literal["tightest", "cheapest", "safest", "fairest"]
JourneyStatus = Literal["PLANNED", "BOOKED", "TRAVELLING", "REPLANNED", "ARRIVED", "CANCELLED"]
SignalType = Literal["gps", "checkin", "official", "arrived", "cancelled"]
CheckinStatus = Literal["moving", "crawling", "stuck"]
AlertLevel = Literal["WATCH", "HEADS_UP", "ACT"]
ProposalType = Literal["planB", "shiftMeetup", "reroute", "stay"]
FogSource = Literal["metar", "forecast", "baseline", "demo"]
AlternativeKind = Literal["stay", "reroute", "planB", "shiftMeetup"]
SegmentMode = Literal["flight", "train", "bus", "taxi"]
ProposalStatus = Literal["PENDING", "ACCEPTED", "REJECTED", "EXPIRED"]

CITY_CODES = ("DEL", "CCU", "BOM", "BLR", "HYD", "MAA")
MODES = ("flight", "train", "bus")
RELAXATIONS = ("noOvernight", "budget+15%", "modes+flight", "modes+bus", "modes+train")
DEAL_CONCESSIONS = ("noOvernight", "budget+15%", "modes+flight", "modes+bus", "modes+train", "budget+30%", "dates-1d", "dates-2d", "later+1d", "later+2d")
PLAN_LABELS = ("tightest", "cheapest", "safest", "fairest")
MAX_MEMBERS = 12
MIN_MEMBERS_TO_PLAN = 2
FREE_TEXT_MAX = 1500
CITIES = {
    "DEL": {"name": "Delhi", "lat": 28.61, "lon": 77.21},
    "CCU": {"name": "Kolkata", "lat": 22.57, "lon": 88.36},
    "BOM": {"name": "Mumbai", "lat": 19.08, "lon": 72.88},
    "BLR": {"name": "Bengaluru", "lat": 12.97, "lon": 77.59},
    "HYD": {"name": "Hyderabad", "lat": 17.39, "lon": 78.49},
    "MAA": {"name": "Chennai", "lat": 13.08, "lon": 80.27},
    "GOA": {"name": "Goa", "lat": 15.38, "lon": 73.83},
}
ALLOWED_TRANSITIONS = {
    "COLLECTING": {"PLANNING"},
    "PLANNING": {"PLANS_READY", "PLANNING_FAILED"},
    "PLANS_READY": {"STALE_PLANS", "LOCKED", "PLANNING"},
    "STALE_PLANS": {"PLANNING"},
    "PLANNING_FAILED": {"PLANNING"},
    "LOCKED": {"TRAVELLING", "ARRIVED"},
    "TRAVELLING": {"ARRIVED"},
    "ARRIVED": set(),
}


class Risk(TypedDict):
    mu: float
    sigma: float
    pCancel: float
    fogExposure: float


class Option(TypedDict):
    optionId: str
    origin: CityCode
    destination: str
    mode: Mode
    depart: int
    arrive: int
    departLocal: str
    arriveLocal: str
    duration: int
    price: int
    overnight: bool
    arrivalPoint: str
    seatsLeft: int
    risk: Risk
    source: NotRequired[Literal["api", "timetable", "mock"]]   # v2.4: absent = "mock"


class Weights(TypedDict):
    cost: int
    time: int
    comfort: int


class AvoidJourney(TypedDict):     # C3: a journey declined in the chat = this mode departing this IST day
    mode: Mode
    date: str                      # "YYYY-MM-DD"


class HardConstraints(TypedDict, total=False):
    modes: list[Mode]
    noOvernight: bool
    earliestDepart: int
    latestArrive: int
    avoid: list[AvoidJourney]


class Member(TypedDict):
    memberId: str
    name: str
    email: Optional[str]
    origin: CityCode
    budget: int
    hard: HardConstraints
    soft: dict            # {"weights": Weights}
    relaxable: list[Relaxation]
    status: MemberStatus
    version: int


class Plan(TypedDict):
    label: PlanLabel
    legs: dict[str, Option]
    window: dict          # {"start", "end", "span"}
    target: int
    risk: dict            # {"pAllByTarget", "pAnyCancelled", "expectedWaitMin"}
    fair: dict            # {"regret": {memberId: float}, "maxRegret", "worstOff"}
    totalCost: int


class Concession(TypedDict):
    member: str
    concession: DealConcession


class ChipIn(TypedDict):
    member: str
    amountInr: int
    overBudgetInr: int


class _OfferBase(TypedDict):
    member: str
    concession: DealConcession
    gain: float | str
    compensationPerOther: Optional[int]
    plan: Plan


class Offer(_OfferBase, total=False):     # C3: optional deal fields
    concessions: list[Concession]
    cost: float
    chipIn: list[ChipIn]


class PlanSet(TypedDict, total=False):
    planSetId: str
    feasible: bool
    blocked: list[str]
    plans: list[Plan]
    offers: list[Offer]
    explanation: str
    explanationFallback: bool
    weatherConfidence: Literal["live", "baseline"]
    createdAt: int


class Estimator(TypedDict, total=False):
    delayMean: float      # seconds
    delayVar: float       # seconds^2
    t: int
    stalenessMin: float
    cancelled: bool


class Journey(TypedDict, total=False):
    memberId: str
    optionId: str
    bookedOptionId: Optional[str]
    origin: CityCode
    mode: Mode
    depart: int
    scheduledArrive: int
    arrivalPoint: str
    status: JourneyStatus
    fogLevel: float
    estimator: Optional[Estimator]


class Signal(TypedDict, total=False):
    type: SignalType
    ts: int
    source: Literal["gps", "checkin", "official"]
    status: CheckinStatus
    delaySec: int
    lat: float
    lon: float


class Assessment(TypedDict):
    assessmentId: str
    worst: Optional[str]
    perMember: dict       # {memberId: {"pMiss": float, "etaEpoch": int}}
    estimates: dict       # {memberId: {"delayMin","sdMin","stalenessMin","cancelled","arrived"}}


# "from" is a Python keyword, so Segment uses the functional TypedDict syntax.
Segment = TypedDict("Segment", {"mode": SegmentMode, "from": str, "to": str, "depart": int, "arrive": int,
                                "price": int, "risk": Risk, "label": str})


class Alternative(TypedDict):
    kind: AlternativeKind
    via: Optional[str]
    segments: list        # list[Segment]
    arriveEpoch: int
    extraCost: int
    pOnTime: float
    needsConcession: Optional[Relaxation]
    newTargetEpoch: Optional[int]
    score: float
    summary: str


class FogPoint(TypedDict, total=False):   # hub/at/fog/source always set; name/lat/lon v2.2 optional
    hub: str
    at: int
    fog: float
    source: FogSource
    name: str
    lat: float
    lon: float


class Proposal(TypedDict, total=False):
    proposalId: str
    type: ProposalType
    member: str
    option: Optional[Option]
    newTargetEpoch: Optional[int]
    status: ProposalStatus
    confirmId: str
    message: dict         # {"subject", "text", "travellerSubject"?, "travellerText"?}
    createdAt: int
    alternatives: list    # list[Alternative], 1-2, best first (v1.1)
    chosenIndex: Optional[int]


# ---------------------------------------------------------------- DynamoDB keys
def pk(group_id: str) -> str:
    return f"GROUP#{group_id}"


class SK:
    META = "META"
    LOCKED_PLAN = "LOCKED_PLAN"
    ALERT = "ALERT"
    LOCK = "LOCK"
    AGENT_USAGE = "AGENT_USAGE"

    @staticmethod
    def member(member_id: str) -> str: return f"MEMBER#{member_id}"
    @staticmethod
    def run_options(run_id: str) -> str: return f"RUN#{run_id}#OPTIONS"
    @staticmethod
    def planset(plan_set_id: str) -> str: return f"PLANSET#{plan_set_id}"
    @staticmethod
    def vote(plan_set_id: str, member_id: str) -> str: return f"VOTE#{plan_set_id}#{member_id}"
    @staticmethod
    def journey(member_id: str) -> str: return f"JOURNEY#{member_id}"
    @staticmethod
    def signal(member_id: str, ts: int, rand4: str) -> str: return f"SIGNAL#{member_id}#{ts}#{rand4}"
    @staticmethod
    def assess(epoch: int) -> str: return f"ASSESS#{epoch}"
    @staticmethod
    def proposal(epoch: int) -> str: return f"PROPOSAL#{epoch}"
    @staticmethod
    def confirm(confirm_id: str) -> str: return f"CONFIRM#{confirm_id}"


FOG_MODES = ("live", "demo")
AUDIENCE_GROUP = "group"


def fog_level_from_visibility(visibility_m: float) -> float:
    """Contract §7.6: <=200 m -> 1.0 (dense), >=2000 m -> 0.0 (clear)."""
    return max(0.0, min(1.0, (2000.0 - float(visibility_m)) / 1800.0))


TTL_DAYS = {"RUN": 14, "PLANSET": 30, "SIGNAL": 3, "ASSESS": 7, "PROPOSAL": 7, "CONFIRM": 2}


# ---------------------------------------------------------------- v2 rooms, login and chat (CONTRACTS.md §8)
ChatPhase = Literal["INTERVIEW", "GROUP_CHAT", "FINALIZING", "LOCKED"]
MessageKind = Literal["text", "welcome", "question", "summary", "suggestion", "finalize", "system"]
Stance = Literal["OK", "NOT_OK", "UNKNOWN"]
InterviewSlot = Literal["origin", "modes", "budget", "availability", "noOvernight", "weights", "relaxable"]

CHAT_PHASES = ("INTERVIEW", "GROUP_CHAT", "FINALIZING", "LOCKED")
MESSAGE_KINDS = ("text", "welcome", "question", "summary", "suggestion", "finalize", "system")
STANCES = ("OK", "NOT_OK", "UNKNOWN")
MANDATORY_SLOTS = ("origin", "modes", "budget", "availability", "noOvernight")   # asked in this order
OPTIONAL_SLOTS = ("weights", "relaxable")
ROOM_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
ROOM_CODE_LENGTH = 6
CHAT_TEXT_MAX = 1000
TRIP_DAYS_MAX = 10
AGENT_AUTHOR = "agent"
CHAT_PHASE_TRANSITIONS = {
    "INTERVIEW": {"GROUP_CHAT"},
    "GROUP_CHAT": {"FINALIZING"},
    "FINALIZING": {"GROUP_CHAT", "LOCKED"},
    "LOCKED": set(),
}
TTL_DAYS["MSG"] = 14


class CurrentProposal(TypedDict):
    planSetId: str
    choice: str           # PlanLabel | "offer:<i>"


class ChatMessage(TypedDict):
    msgId: str            # "<epoch ms 13 digits>-<rand4>"
    ts: int               # epoch seconds
    channel: str          # "group" | "private:<memberId>"
    author: str           # memberId | "agent"
    kind: MessageKind
    text: str
    data: Optional[dict]  # per-kind shapes: CONTRACTS.md §8.5


class _InterviewStateBase(TypedDict):
    slots: dict           # origin, modes, budget, earliestDepart, latestArrive, noOvernight, weights, relaxable (all optional)
    missing: list[InterviewSlot]
    done: bool
    turns: int
    lastAnsweredMsgId: Optional[str]


class InterviewState(_InterviewStateBase, total=False):
    declinedChipIn: bool  # C3: set in the group chat when the member says no to a chip-in


class StanceItem(TypedDict):
    stance: Stance
    proposal: CurrentProposal
    reason: str
    at: int


class FinalizeItem(TypedDict):
    at: int
    proposal: CurrentProposal


def pk_room_code(code: str) -> str:
    return f"ROOMCODE#{code.upper()}"


def pk_user(sub: str) -> str:
    return f"USER#{sub}"


def sk_user_room(group_id: str) -> str:
    return f"ROOM#{group_id}"


def sk_msg(msg_id: str) -> str:
    return f"MSG#{msg_id}"


def sk_interview(member_id: str) -> str:
    return f"INTERVIEW#{member_id}"


def sk_stance(member_id: str) -> str:
    return f"STANCE#{member_id}"


def sk_finalize(member_id: str) -> str:
    return f"FINALIZE#{member_id}"


def private_channel(member_id: str) -> str:
    return f"private:{member_id}"


def new_msg_id(epoch_ms: int, rand4: str) -> str:
    """msgId sorts by time: 13-digit zero-padded epoch ms + '-' + 4 hex chars."""
    return f"{int(epoch_ms):013d}-{rand4}"


def is_room_code(code: str) -> bool:
    return (isinstance(code, str) and len(code) == ROOM_CODE_LENGTH
            and all(c in ROOM_CODE_ALPHABET for c in code.upper()))


# ---------------------------------------------------------------- v2.1 Moments feed (CONTRACTS.md §9)
MomentSource = Literal["member", "converge"]
MomentEvent = Literal["hub", "delay", "fog", "reroute", "arrived"]

MOMENT_SOURCES = ("member", "converge")
MOMENT_EVENTS = ("hub", "delay", "fog", "reroute", "arrived")
MOMENT_IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png"}
MOMENT_MAX_BYTES = 5 * 1024 * 1024
MOMENT_TEXT_MAX = 140
MOMENT_STOP_MAX = 60
MOMENT_UPLOAD_EXPIRES_S = 300
MOMENT_PHOTO_URL_EXPIRES_S = 900
MOMENT_FEED_LIMIT = 100
TTL_DAYS["MOMENT"] = 30


class Moment(TypedDict):
    momentId: str
    memberId: str
    name: str
    source: MomentSource
    text: str
    stop: Optional[str]
    ts: int
    photoKey: Optional[str]
    photoUrl: Optional[str]          # presigned GET, only in API responses (never stored)
    event: Optional[MomentEvent]


def moment_sk(ts: int, moment_id: str) -> str:
    return f"MOMENT#{int(ts)}#{moment_id}"


def moment_key_sk(member_id: str, event_key: str) -> str:
    return f"MOMENTKEY#{member_id}#{event_key}"


def moment_state_sk(member_id: str) -> str:
    return f"MOMENTSTATE#{member_id}"


def moment_photo_key(group_id: str, moment_id: str, content_type: str) -> str:
    return f"moments/{group_id}/{moment_id}.{MOMENT_IMAGE_TYPES[content_type]}"
