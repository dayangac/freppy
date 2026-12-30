from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Pin(Model):
    number: str
    name: str = ""
    etype: str = "unspecified"
    net: str | None = None
    no_connect: bool = False
    alternates: list[str] = []


class Placement(Model):
    x: float
    y: float
    rotation: float = 0
    side: Literal["top", "bottom"] = "top"


class Label(Model):
    """Reference text. Board coordinates in mm, `x, y` is the text centre."""

    x: float
    y: float
    rotation: float = 0
    size: float = 1
    thickness: float = 0.15
    hidden: bool = False


class Mark(Label):
    """A pin name printed beside its pad."""

    text: str


class Part(Model):
    """`joined`: pad groups that the footprint connects on purpose."""

    ref: str
    value: str = ""
    mpn: str | None = None
    lib_id: str | None = None
    footprint: str | None = None
    datasheet: str | None = None
    dnp: bool = False
    pins: list[Pin] = []
    joined: list[list[str]] = []
    placement: Placement | None = None
    label: Label | None = None
    marks: list[Mark] = []
    fields: dict[str, str] = {}

    def pin(self, number: str) -> Pin | None:
        return next((p for p in self.pins if p.number == number), None)


class Node(Model):
    ref: str
    pin: str


class Net(Model):
    """`volts` is the highest normal voltage, where the plan of a build states it."""

    name: str
    nodes: list[Node] = []
    volts: float | None = None


class Pad(Model):
    """x, y is always on copper. Shape fields are in the pad frame, before rotation.

    Rotation is counter-clockwise on screen with y down. `polygons`, when set, replaces
    width and height as the copper. `corner` is a radius. A slot has `drill` along pad x
    and `drill_height` along pad y. No *.Cu layer means a paste or mask aperture only.
    """

    ref: str
    number: str
    net: str | None = None
    x: float
    y: float
    width: float
    height: float
    rotation: float = 0
    shape: str = "rect"
    layers: list[str] = []
    drill: float | None = None
    corner: float = 0
    polygons: list[list[tuple[float, float]]] = []
    drill_height: float | None = None
    drill_offset: tuple[float, float] = (0, 0)
    plated: bool = True


class Track(Model):
    net: str | None = None
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    layer: str


class Via(Model):
    net: str | None = None
    x: float
    y: float
    size: float
    drill: float
    layers: list[str] = []


class Zone(Model):
    """`polygon` is the drawn outline. `filled` is saved copper per layer, stale after any edit.
    `solid` joins pads of the net without thermal spokes."""

    net: str | None = None
    layers: list[str] = []
    polygon: list[tuple[float, float]] = []
    keepout: bool = False
    solid: bool = False
    filled: dict[str, list[list[tuple[float, float]]]] = {}


class Copper(Model):
    """Copper drawn as a graphic. `ref` is empty for board graphics."""

    ref: str = ""
    net: str | None = None
    layer: str
    polygon: list[tuple[float, float]]


class Board(Model):
    """All lengths in millimetres, y axis pointing down as in KiCad."""

    outline: list[list[tuple[float, float]]] = []
    layers: list[str] = []
    thickness: float = 1.6
    pads: list[Pad] = []
    tracks: list[Track] = []
    vias: list[Via] = []
    zones: list[Zone] = []
    copper: list[Copper] = []


class Design(Model):
    name: str
    format: Literal["kicad", "tscircuit"]
    source: str
    parts: list[Part] = []
    nets: list[Net] = []
    board: Board | None = None
    warnings: list[str] = []

    def part(self, ref: str) -> Part | None:
        return next((p for p in self.parts if p.ref == ref), None)

    def net(self, name: str) -> Net | None:
        return next((n for n in self.nets if n.name == name), None)


class Cite(Model):
    source: str
    page: int | None = None
    quote: str = ""
    read_on: str | None = None


class PinFact(Model):
    number: str
    name: str
    function: str = ""
    direction: Literal["input", "output", "bidirectional", "power", "passive", "nc"] | None = None
    alternates: list[str] = []
    requirement: str = ""
    cite: Cite | None = None


class Limit(Model):
    parameter: str
    pin: str | None = None
    min: float | None = None
    typ: float | None = None
    max: float | None = None
    unit: str
    kind: Literal["absolute", "recommended", "typical"]
    cite: Cite | None = None


class PartFacts(Model):
    """`partly_verified`: 10% to 25% of the pin table failed the citation check and was left out."""

    mpn: str
    package: str | None = None
    pins: list[PinFact] = []
    partly_verified: bool = False
    limits: list[Limit] = []
    requirements: list[PinFact] = []
    source: str


class Severity(StrEnum):
    error = "error"
    warning = "warning"
    info = "info"


class FindingStatus(StrEnum):
    open = "open"
    dismissed = "dismissed"
    fixed = "fixed"
    fix_failed = "fix_failed"


class Location(Model):
    ref: str | None = None
    pin: str | None = None
    net: str | None = None
    x: float | None = None
    y: float | None = None


class EditOp(Model):
    """One change to a design. `op` picks which other fields are required."""

    op: Literal["connect", "disconnect", "set_value", "set_footprint", "add_part", "remove_part"]
    ref: str
    pin: str | None = None
    net: str | None = None
    value: str | None = None
    footprint: str | None = None
    part: Part | None = None


class Fix(Model):
    summary: str
    edits: list[EditOp] = []


class Finding(Model):
    id: str
    rule: str
    severity: Severity
    title: str
    detail: str
    locations: list[Location] = []
    evidence: list[Cite] = []
    confidence: float = Field(1.0, ge=0, le=1)
    origin: Literal["check", "review", "native", "external"] = "check"
    status: FindingStatus = FindingStatus.open
    verdict: str = ""
    is_gap: bool = False
    fix: Fix | None = None
    proof: Literal["code", "datasheet", "model"] | None = None

    @model_validator(mode="after")
    def _default_proof(self) -> Finding:
        if self.proof is None:
            self.proof = "code" if self.origin in ("check", "native") else "model"
        return self


class RepairAttempt(Model):
    finding_id: str
    round: int
    fix: Fix | None = None
    outcome: Literal[
        "accepted", "rejected", "rolled_back", "no_fix", "not_recheckable", "needs_human"
    ]
    layout: Literal["none", "updated", "not_updated"] = "none"
    reason: str = ""


class StageName(StrEnum):
    ingest = "ingest"
    native = "native"
    facts = "facts"
    checks = "checks"
    review = "review"
    verify = "verify"
    repair = "repair"
    recheck = "recheck"
    report = "report"


class RunStatus(StrEnum):
    queued = "queued"
    running = "running"
    waiting = "waiting"
    passed = "passed"
    failed = "failed"
    error = "error"
    cancelled = "cancelled"
    skipped = "skipped"


class Usage(Model):
    """`unpriced` counts the calls whose price nobody told; `cost_usd` leaves them out."""

    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0
    calls: int = 0
    unpriced: int = 0

    def price(self) -> str:
        if not self.unpriced:
            return f"${self.cost_usd:.2f}"
        calls = f"{self.unpriced} call{'s' * (self.unpriced > 1)}"
        if not self.cost_usd:
            return f"unknown price for {calls}"
        return f"${self.cost_usd:.2f} plus an unknown price for {calls}"


ModelJob = Literal["review", "facts", "verify", "build", "chat"]


class WorkerChoice(Model):
    worker: str = Field(max_length=80)
    model: str = Field(max_length=200)


class RunConfig(Model):
    """Calls and tokens can be limited too, for models without a known price. `jobs` names other
    models for some jobs."""

    model: str = "claude-sonnet-5-5"
    worker: str = "claude-cli"
    max_cost_usd: float = 5.0
    max_repair_rounds: int = 2
    concurrency: int = 3
    repair: bool = True
    require_approval: bool = True
    deep: bool = False
    max_calls: int | None = Field(None, ge=1)
    max_tokens: int | None = Field(None, ge=1)
    jobs: dict[ModelJob, WorkerChoice] = {}


class EventType(StrEnum):
    run_started = "run_started"
    run_finished = "run_finished"
    stage_started = "stage_started"
    stage_finished = "stage_finished"
    stage_stale = "stage_stale"
    worker_started = "worker_started"
    worker_finished = "worker_finished"
    finding = "finding"
    approval_requested = "approval_requested"
    approval_resolved = "approval_resolved"
    author = "author"
    log = "log"


class Event(Model):
    seq: int
    ts: float
    run_id: str
    type: EventType
    stage: StageName | None = None
    data: dict[str, Any] = {}


class StageResult(Model):
    """`added` and `changed` are finding ids; `changed` means status, severity or verdict."""

    usage: Usage = Usage()
    seconds: float = 0
    added: list[str] = []
    changed: list[str] = []


class Run(Model):
    """`unchecked_parts` leaves out passives, connectors and mechanical parts."""

    id: str
    design_path: str
    config: RunConfig
    status: RunStatus = RunStatus.queued
    created: float
    finished: float | None = None
    stages: dict[StageName, RunStatus] = {}
    findings: list[Finding] = []
    faults: list[list[str]] = []
    not_checked: list[str] = []
    unchecked_parts: list[str] = []
    results: dict[StageName, StageResult] = {}
    repairs: list[RepairAttempt] = []
    usage: Usage = Usage()
    needs_repairs: bool = False
    error: str | None = None


class Machine(Model):
    """What a fab house or machine can make. Lengths in millimetres; None means not published."""

    name: str
    kind: Literal["fab", "mill", "laser"]
    max_layers: int
    min_track: float
    min_gap: float
    min_drill: float
    min_annular: float | None = None
    min_via_annular: float | None = None
    edge_clearance: float | None = None
    min_hole_gap: float | None = None
    min_text: float | None = None
    min_text_width: float | None = None
    max_size: tuple[float, float] | None = None
    tool_diameter: float | None = None
    plated_holes: bool = True
    solder_mask: bool = True
    copper_um: float = 35
    source: Cite | None = None


class PartShape(Model):
    """A component footprint in its own frame, origin at the placement point."""

    name: str
    pads: list[Pad] = []
    courtyard: list[tuple[float, float]] = []
    pin_names: dict[str, str] = {}
    mpn: str | None = None
    source: str
    evidence: list[Cite] = []
    warnings: list[str] = []


class RouteResult(Model):
    design: Design
    complete: bool
    unrouted: list[tuple[str, Node, Node]] = []
    findings: list[Finding] = []
    seconds: float = 0


class Candidate(Model):
    id: str
    parent: str | None = None
    design: Design | None = None
    legal: bool = False
    score: float | None = None
    metrics: dict[str, float] = {}
    findings: list[Finding] = []
    step: Literal["program", "place", "route", "check", "done"] = "program"
    unrouted: list[tuple[str, Node, Node]] = []
    lost_because: str = ""
    note: str = ""


class Outline(Model):
    """The board edge. `fit` hugs the parts, every other shape is kept exactly. Millimetres."""

    shape: Literal["fit", "rect", "circle", "polygon"] = "fit"
    width: float | None = Field(None, gt=0, le=1000)
    height: float | None = Field(None, gt=0, le=1000)
    corner: float = Field(1.0, ge=0, le=100)
    margin: float = Field(1.0, ge=0, le=100)
    points: list[tuple[float, float]] = Field([], max_length=500)

    @model_validator(mode="after")
    def _complete(self) -> Outline:
        if self.shape == "rect" and not (self.width and self.height):
            raise ValueError("a rect needs width and height")
        if self.shape == "circle" and not self.width:
            raise ValueError("a circle needs width, its diameter")
        if self.shape == "polygon" and len(self.points) < 3:
            raise ValueError("a polygon needs 3 points or more")
        return self


Layers = Literal[1, 2, 4]


class BuildConfig(Model):
    """`outline` and `layers` win over the description; None leaves them to it."""

    machine: str = "generic-fab"
    outline: Outline | None = None
    layers: Layers | None = None
    candidates: int = Field(1, ge=1, le=10_000)
    seed: int = 0
    model: str = "claude-sonnet-5-5"
    worker: str = "claude-cli"
    max_cost_usd: float = Field(5.0, gt=0)
    max_calls: int | None = Field(None, ge=1)
    max_tokens: int | None = Field(None, ge=1)
    jobs: dict[ModelJob, WorkerChoice] = {}
    # Ready blocks a person allowed: none, their ids, or `all`.
    blocks: list[str] = Field([], max_length=20)


class Build(Model):
    """`passed` needs a legal best board that KiCad DRC also accepted, see `kicad_checked`."""

    id: str
    spec: str
    parent: str | None = None
    config: BuildConfig = BuildConfig()
    status: RunStatus = RunStatus.queued
    created: float
    finished: float | None = None
    candidates: list[Candidate] = []
    best: str | None = None
    kicad: Literal["not_run", "accepted", "rejected"] = "not_run"
    kicad_checked: bool = False
    reasons: list[str] = []
    usage: Usage = Usage()
    error: str | None = None


class Target(Model):
    """Something to show in the side panel."""

    tab: str = Field(pattern=r"^(board|frep|circuit|findings|layouts|report|steps|x-[a-z0-9-]+)$")
    design_path: str | None = None
    run_id: str | None = None
    build_id: str | None = None
    candidate_id: str | None = None
    finding_id: str | None = None
    refs: list[str] = []
    nets: list[str] = []


class ChatAction(Model):
    name: str
    args: dict[str, Any] = {}
    status: RunStatus = RunStatus.running
    summary: str = ""
    run_id: str | None = None
    build_id: str | None = None
    seconds: float = 0
    usage: Usage = Usage()


class ChatItem(Model):
    """`text` is untrusted. An item that changes is sent again whole, with the same id."""

    id: str
    ts: float
    kind: Literal["user", "say", "action", "ask", "error"]
    text: str = ""
    action: ChatAction | None = None
    options: list[str] = []
    targets: list[Target] = []


class ChatConfig(Model):
    model: str = "claude-sonnet-5-5"
    worker: str = "claude-cli"
    machine: str = "jlcpcb-2layer"
    outline: Outline | None = None
    layers: Layers | None = None
    max_cost_usd: float = 5.0
    max_calls: int | None = Field(None, ge=1)
    max_tokens: int | None = Field(None, ge=1)
    jobs: dict[ModelJob, WorkerChoice] = {}


class Chat(Model):
    """`usage` includes the runs and builds that the chat started."""

    id: str
    title: str = ""
    created: float
    updated: float
    status: Literal["idle", "working", "waiting"] = "idle"
    config: ChatConfig = ChatConfig()
    design_path: str | None = None
    run_ids: list[str] = []
    build_ids: list[str] = []
    usage: Usage = Usage()
    items: list[ChatItem] = []


class ChatEvent(Model):
    """Exactly one of `item` and `chat` is set; `chat` has no items."""

    seq: int
    ts: float
    item: ChatItem | None = None
    chat: Chat | None = None


class FieldMap(Model):
    """Distance to copper on one layer, sampled on a grid, y down like the board.

    The arrays are base64 of little-endian values, row by row. Distances are int16 in micrometres,
    negative inside, clipped to the range. Indexes are uint16 into `nets`.
    """

    layer: str
    layers: list[str]
    x: float
    y: float
    step: float
    width: int
    height: int
    nets: list[str | None]
    distance: str
    nearest: str
    other: str
    outline: str | None = None
    min_gap: float | None = None


class PartField(Model):
    """`text` is the part's copper as a formula of shapes, `loops` its zero line per layer."""

    ref: str
    footprint: str | None = None
    text: str
    tree: dict[str, Any]
    loops: dict[str, list[list[tuple[float, float]]]] = {}


class FieldLine(Model):
    """One shape of the board as text. `text` is untrusted, because it holds names."""

    text: str
    layers: list[str] = []
    ref: str | None = None
    pin: str | None = None
    net: str | None = None


class FieldProgram(Model):
    """The whole board as a list of shapes, grouped by part, then tracks, vias and zones."""

    lines: list[FieldLine]
