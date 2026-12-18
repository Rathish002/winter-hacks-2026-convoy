"""Converge contracts v1.1 (Python mirror of shared/contracts/CONTRACTS.md).
Shipped to every Lambda through the CommonLayer. Do not edit without a contracts/* PR."""
from __future__ import annotations

from typing import Literal, Optional, TypedDict

CityCode = Literal["DEL", "CCU", "BOM", "BLR", "HYD", "MAA"]
Mode = Literal["flight", "train", "bus"]
Relaxation = Literal["noOvernight", "budget+15%", "modes+flight", "modes+bus", "modes+train"]
GroupStatus = Literal["COLLECTING", "PLANNING", "PLANS_READY", "STALE_PLANS", "PLANNING_FAILED", "LOCKED", "TRAVELLING", "ARRIVED"]
MemberStatus = Literal["SUBMITTED", "NEEDS_INFO"]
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


class Weights(TypedDict):
    cost: int
    time: int
    comfort: int


class HardConstraints(TypedDict, total=False):
    modes: list[Mode]
    noOvernight: bool
    earliestDepart: int
    latestArrive: int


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


class Offer(TypedDict):
    member: str
    concession: Relaxation
    gain: float | str
    compensationPerOther: Optional[int]
    plan: Plan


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


class FogPoint(TypedDict):
    hub: str
    at: int
    fog: float
    source: FogSource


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
