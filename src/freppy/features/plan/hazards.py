from __future__ import annotations

import re
from dataclasses import dataclass

from .model import BoardPlan, Question, Supply

FLAGS = re.IGNORECASE


@dataclass(frozen=True)
class Hazard:
    """Something that commonly ruins a first board, recognised from the user's words."""

    kind: str
    words: re.Pattern[str]
    but_not: re.Pattern[str] | None
    warning: str
    question: str = ""
    proposal: str = ""
    options: tuple[str, ...] = ()
    changes: str = ""
    # Words that already answer the question.
    known: re.Pattern[str] | None = None

    def found(self, text: str) -> str:
        """The first words that mean this, or an empty text."""
        rest = self.but_not.sub(" ", text) if self.but_not else text
        match = self.words.search(rest)
        return " ".join(match[0].split()) if match else ""


def _p(text: str) -> re.Pattern[str]:
    return re.compile(text, FLAGS)


MAINS = Hazard(
    "mains",
    _p(
        r"\bmains\b|\b(?:wall|power) (?:socket|outlet)s?\b|\bline voltage\b"
        r"|\b(?:85|1[12]0|115|2[2-4]0|265)\s*(?:v(?:olts?)?\s*(?:ac)?|vac)\b"
    ),
    _p(
        r"\b(?:no|not|without|never)\s+(?:any\s+)?mains\b"
        r"|\b(?:mains|wall)[\s-]+(?:adapt[eo]r|power supply|supply|charger|wart|plug)s?\b"
    ),
    "Mains voltage can kill, and freppy does not check the distances and insulation it needs.",
    "Where does the mains voltage end?",
    "In a finished, certified supply or relay module off this board",
    ("On this board, and an expert checks it",),
    "Whether mains reaches this board at all",
)
SWITCH = Hazard(
    "switch",
    _p(r"\b(?:relay|contactor|triac|ssr)s?\b"),
    _p(
        r"\b(?:no|without) (?:a |any )?relays?\b|\brelay (?:module|board)s?(?= off\b)"
        r"|\b(?:for|to|drives?) (?:an? |the )?(?:external|separate|finished) relays?(?: module| board)?s?\b"
    ),
    "Contacts of a relay are planned for low voltage. Mains on them needs an expert, because freppy "
    "does not check the distances and insulation it needs.",
    "What will the relay switch?",
    "Low voltage, up to 30 V",
    ("Something else, and an expert checks it",),
    "The distances around the contacts, and whether an expert has to check the board",
    # The voltage of the load, not that of the coil; mains has its own question.
    _p(
        r"\b(?:switch\w*|control\w*|turn\w*|power\w*|loads?|contacts?)\b[^.;,]{0,40}?"
        r"\b(?:[1-9]|[12]\d|30)(?:[.,]\d+)?\s*v(?:olts?|dc)?\b(?!\s*(?:relay|coil|dc relay))"
        rf"|{MAINS.words.pattern}"
    ),
)
CAR = Hazard(
    "car",
    _p(
        r"\b(?:car|vehicle|truck|lorry|van|camper|motor(?:cycle|bike|home)|boat|tractor)(?:'s)?"
        r"(?:\s+\w+)?\s+(?:batter(?:y|ies)|electr\w+|suppl(?:y|ies)|power|socket|fuse ?box|lighter)\b"
        r"|\b(?:in|from|for) (?:my|a|the|our) (?:car|van|truck|camper|motor(?:cycle|bike|home)|boat)\b"
        r"|\bcigarette lighter\b|\bautomotive\b|\blead[- ]acid\b"
    ),
    _p(r"\b(?:rc|toy|model|robot|slot|remote[- ]control(?:led)?)[- ](?:car|truck|boat)\b"),
    "A 12 V vehicle supply runs at up to 14.5 V, and spikes on it reach 40 V and more.",
    "Which protection does the vehicle input get?",
    "A fuse, reverse polarity protection and a surge clamp",
    ("None, a finished supply sits in front",),
    "The parts at the input, and the voltage the regulator must survive",
    _p(r"\b(?:tvs|surge|load dump|transient)\b"),
)
LITHIUM = Hazard(
    "lithium",
    _p(r"\bli-?\s?po(?:ly)?s?\b|\bli-?\s?(?:ion|fe\w*)\b|\blithium\b|\b(?:18650|21700|14500)s?\b"),
    _p(r"\blithium\s+(?:coin|button|primary)\b|\bcr\s?\d{4}\b(?:\s+lithium)?|\blithium\s+cr\s?\d{4}\b"),
    "A lithium cell can catch fire if it is shorted, overcharged or drained too far.",
    "Does the cell have its own protection circuit?",
    "Yes, only protected cells are used",
    ("No, protect it on this board",),
    "A protection chip and two transistors in the battery line",
    _p(r"\bprotected (?:cell|battery|lipo|li-?ion)|protection circuit|\bbms\b|built[- ]in protection"),
)
MOTOR = Hazard(
    "motor",
    _p(r"\b(?:motor|servo|pump|solenoid|relay|fan|electromagnet|contactor)s?\b"),
    _p(r"\b(?:no|without) (?:a |any )?(?:motor|relay|fan)s?\b|\bmotor(?:cycle|bike|home)s?\b"),
    "Motors and coils draw several times their running current at the start and kick back when "
    "switched off. Copper is sized for the current in this plan only.",
)
CABLE = Hazard(
    "cable",
    _p(
        r"\b(?:[2-9]|[1-9]\d+)(?:[.,]\d+)?\s*(?:m|met(?:er|re)s?)\b(?=[^.;]{0,30}\b(?:cable|wire|lead|away|long))"
        r"|\b(?:cable|wire|lead)s?\b[^.;]{0,25}\b(?:[2-9]|[1-9]\d+)(?:[.,]\d+)?\s*(?:m|met(?:er|re)s?)\b"
        r"|\blong (?:cable|wire|lead)s?\b|\b(?:outdoors?|in the garden|greenhouse)\b"
    ),
    None,
    "Long cables pick up static and spikes and lose voltage on the way.",
    "Do the pins at the long cable get protection?",
    "Yes, a series resistor and a clamp on each line",
    ("No, the cable stays inside one case",),
    "The parts between that connector and the chip",
    _p(r"\b(?:esd|tvs|rs-?485|can bus|surge)\b"),
)
HAZARDS = (MAINS, SWITCH, CAR, LITHIUM, MOTOR, CABLE)
# Highest voltage that is safe to touch in dry rooms.
TOUCH_VOLTS = 60


def in_words(text: str) -> list[tuple[Hazard, str]]:
    return [(h, words) for h in HAZARDS if (words := h.found(text))]


def asks(text: str) -> list[Question]:
    """Questions that the words raise and do not answer."""
    return [
        Question(
            id=h.kind, about=h.kind, text=h.question, proposal=h.proposal,
            options=list(h.options), changes=h.changes,
        )
        for h, _ in in_words(text)
        if h.question and not (h.known and h.known.search(text))
    ]  # fmt: skip


def told_to_model(text: str) -> str:
    """What the parts list has to follow, so that it agrees with the proposals on the page."""
    lines = [f"- {q.text} {q.proposal}. This decides: {q.changes}." for q in asks(text)]
    if not lines:
        return ""
    return (
        "\n\nThese points are already put to the user with the answer given here. Follow that answer "
        "in the parts list and do not ask about them:\n" + "\n".join(lines)
    )


def _heavy(s: Supply) -> bool:
    return s.flow != "inside" and (s.amps.value is None or s.amps.value >= 0.5)


def current_question(supplies: list[Supply]) -> Question | None:
    """Asks for the current that decides the copper, if only a guess is known."""
    open_ones = [s for s in supplies if s.amps.basis == "assumed" and _heavy(s)]
    if not open_ones:
        return None
    s = max(open_ones, key=lambda s: (s.flow == "out", s.amps.value or 0))
    guess = f"{s.amps.value:g} A" if s.amps.value else "1 A"
    return Question(
        id="current", about=f"current:{s.id}", text=f"How much current does {s.name} carry at most?",
        proposal=guess, changes="Track width, connector and regulator",
    )  # fmt: skip


def words_of(plan: BoardPlan) -> str:
    """The user's words, and the plan's own, which are English whatever the user speaks."""
    names = [s.name for s in plan.supplies]
    return "\n".join([plan.description, plan.purpose, *names, *(p.role for p in plan.parts)])


def warnings(plan: BoardPlan) -> list[tuple[str, str]]:
    """What the words and the plan as it stands say against an easy first board."""
    found = {h.kind: h.warning for h, _ in in_words("\n".join([words_of(plan), *plan.notes]))}
    live = [s for s in plan.supplies if (s.volts.value or 0) > TOUCH_VOLTS]
    if live:
        found["mains"] = f"{live[0].name} has {live[0].volts.value:g} V. {MAINS.warning}"
    for s in plan.supplies:
        if s.amps.value is None and s.flow != "inside":
            found[f"current:{s.id}"] = (
                f"No current is known for {s.name}, so its copper cannot be checked."
            )
    for p in plan.parts:
        fed = [s for s in plan.supplies if p.ref in s.at and s.flow != "out" and s.volts.value]
        if p.range and p.range.value and fed and fed[0].volts.value > p.range.value:
            found[f"range:{p.ref}"] = (
                f"{p.value} takes at most {p.range.value:g} V, but {fed[0].name} has "
                f"{fed[0].volts.value:g} V ({p.range.cite})."
            )
    return list(found.items())
