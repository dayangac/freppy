from __future__ import annotations

import re

from ...models import EditOp, Fix, Part, PartFacts, Pin
from .. import names, values
from ..circuit import Circuit, at
from ..registry import Hit, rule
from .power import KNOWN_KINDS, MAX_DIVIDER, decouplers, reference

_FEEDBACK = {"FB", "VFB", "ADJ", "FEEDBACK"}
_OUTPUT = {"OUT", "VOUT", "VO", "VOS", "OUTPUT"}
_SWITCH = {"SW", "LX", "PH"}
_INPUT = {"IN", "VIN", "PVIN", "AVIN"}
_DIVIDER = re.compile(r"divider|resistors?\b|resistive", re.IGNORECASE)
_TIE = re.compile(
    r"\b(?:connect|tie|short|strap)\w*\b.*\b(?:[ap]?gnd|ground|v?in|vcc|vdd|v?out)\b", re.IGNORECASE
)
_VERSION = re.compile(r"\b(?:version|option|variant|device)s?\b", re.IGNORECASE)
_FIXED = re.compile(
    r"\bfixed\b(?!\s*-?\s*(?:frequency|on-?time|switching|current|delay|\d+(?:\.\d+)?\s*[kM]?Hz))",
    re.IGNORECASE,
)
_ADJUSTABLE = re.compile(
    r"\badj(?:ustable)?\b(?!\s*-?\s*(?:frequency|current|soft|switching|delay|dead))", re.IGNORECASE
)
_FIXED_NAME = re.compile(r"[-_](?:\d{1,2}\.\d{1,2}|\d{1,2}V\d{0,2}|12|15|18|25|28|30|33|50)(?!\d)")


def _named(c: Circuit, part: Part, wanted: set[str]) -> list[Pin]:
    return [p for p in part.pins if c.net(part, p) and c.pin_tokens(part, p) & wanted]


def _outputs(c: Circuit, part: Part) -> set[str]:
    """The regulated output: output and sense pins, and the far side of the inductor."""
    found = {c.net(part, p) for p in _named(c, part, _OUTPUT)}
    for pin in _named(c, part, _SWITCH):
        found |= {far for _, far in c.neighbours(c.net(part, pin), "L")}
    return {net for net in found if not names.is_ground(net)}


def _same_part(lib: str, name: str) -> bool:
    """False only when both look like part numbers of one family that differ."""
    lib, name = lib.upper(), name.upper()
    if lib[:4] != name[:4] or not re.search(r"\d", name):
        return True
    return lib.startswith(name) or name.startswith(lib)


def _fixed_suffix(name: str, sheet: PartFacts) -> bool:
    """A voltage in the part number, unless it is the reference of an adjustable part."""
    match, known = _FIXED_NAME.search(name), reference(sheet)
    if not match:
        return False
    text = match[0][1:].upper().rstrip("V").replace("V", ".")
    return not known or abs(float(text) - known[0]) > 0.05 * known[0]


def _version(part: Part, sheet: PartFacts, text: str) -> str | None:
    """Whether the fitted part is the fixed or the adjustable version, when that is certain."""
    lib = (part.lib_id or "").rsplit(":", 1)[-1]
    own = [x for x in (part.mpn, part.value) if x]
    said = [*own, sheet.mpn]
    if all(_same_part(lib, x) for x in own):
        said += [lib, *(v for k, v in part.fields.items() if k.lower() == "description")]
    kinds = {"fixed" for x in said if _FIXED.search(x)}
    kinds |= {"fixed" for x in [*own, sheet.mpn] if _fixed_suffix(x, sheet)}
    kinds |= {"adjustable" for x in said if _ADJUSTABLE.search(x)}
    if kinds:
        return kinds.pop() if len(kinds) == 1 else None
    return None if _FIXED.search(text) else "adjustable"


def _may_be_tied(text: str) -> bool:
    """The sheet lets this very part strap the pin, for example to pick a preset output."""
    clauses = re.split(r"(?<=[.;])\s+|,\s*|\bor\b", text)
    return any(
        _TIE.search(x) and not _DIVIDER.search(x) and not _VERSION.search(x) for x in clauses
    )


@rule("feedback-tied", "Feedback pin tied straight to a rail", "error", ["facts"])
def feedback_tied(c: Circuit):
    for part in c.of_kind("U", "Q"):
        sheet = c.facts.get(part.ref)
        for pin in _named(c, part, _FEEDBACK) if sheet else []:
            rows = [
                f for f in [*sheet.pins, *sheet.requirements] if f.number == pin.number and f.cite
            ]
            text = " ".join(f"{f.function}. {f.requirement}" for f in rows)
            if not _DIVIDER.search(text) or _may_be_tied(text):
                continue
            net, outputs = c.net(part, pin), _outputs(c, part)
            reached = {net} if c.is_rail(net) else c.joined(net, 0)
            if reached & outputs:
                continue
            # An LM317 or an inverting supply may hold this pin at board ground.
            grounded = any(
                names.is_ground_pin(c.pin_name(part, p)) and names.is_ground(c.net(part, p))
                for p in part.pins
            )
            low = next((n for n in sorted(reached) if names.is_ground(n)), None)
            high = next((n for n in sorted(reached) if c.is_positive(n)), None)
            tied = low or (high if outputs else None)
            version = _version(part, sheet, text)
            if not tied or not grounded or version == "fixed":
                continue
            source = next((c.net(part, p) for p in _named(c, part, _INPUT)), "its input")
            effect = (
                f"The regulator never sees its reference voltage, so it drives the output up "
                f"towards {source}, which can destroy the load."
                if low
                else "The regulator sees its output as too high, so it stays off, and the pin may "
                "be overstressed."
            )
            doubt = (
                ""
                if version
                else " The sheet also covers fixed-output versions, and nothing on the part says "
                "which one is fitted. A fixed version may be wired this way."
            )
            name = c.pin_name(part, pin)
            fix = _add_divider(c, part, pin, outputs, text) if version and tied == net else None
            yield Hit(
                title=f"{part.ref} {name} is tied to {tied} instead of a divider",
                detail=f"The adjustable version needs a resistor divider from its output to "
                f"{name}. {effect}{doubt}",
                locations=[at(part, pin, net)],
                evidence=[c.cite_net(net), *(f.cite for f in rows)],
                confidence=0.9 if version else 0.6,
                severity="error" if version else "warning",
                fix=fix,
            )


def _add_divider(c: Circuit, part: Part, pin: Pin, outputs: set[str], text: str) -> Fix | None:
    """A divider for the voltage the output net's name states."""
    known, ground = reference(c.facts[part.ref]), c.ground_net(part)
    if not known or not ground or len(outputs) != 1:
        return None
    (output,) = outputs
    wanted, bottom = c.volts(output), 100e3
    caps = re.findall(r"(?:exceed|below|less than)\D{0,12}(\d+(?:\.\d+)?)\s*k\s*(?:Ω|Ω|ohm)", text)
    if not wanted or wanted <= known[0] or any(float(x) * 1e3 < bottom for x in caps):
        return None
    top = values.standard(bottom * (wanted / known[0] - 1), precise=True)
    if top > MAX_DIVIDER:
        return None
    net = c.new_net(f"{part.ref}_FB")
    return Fix(
        summary=f"Add a {values.ohms(top)} / 100k divider that sets {output} to {wanted:g} V",
        edits=[
            EditOp(op="connect", ref=part.ref, pin=pin.number, net=net),
            c.new_part("R", values.ohms(top), output, net),
            c.new_part("R", "100k", net, ground),
        ],
    )


_OUTPUT_CAP = re.compile(r"output cap|capacit\w*.*\bfrom V?OUT\b", re.IGNORECASE)
_NOT_NEEDED = re.compile(
    r"not (?:required|needed|necessary)|optional|without (?:an? )?(?:output )?cap", re.IGNORECASE
)
_MUST = re.compile(r"\brequired\b|\bmust\b|\bneed(?:s|ed)?\b|or (?:larger|greater)", re.IGNORECASE)
_SHOULD = re.compile(r"\brecommended\b|\buse an?\b|\bstable with\b", re.IGNORECASE)
_MICROFARADS = re.compile(r"(\d+(?:\.\d+)?)\s*[uµμ]F")


def _output_cap_need(sheet: PartFacts) -> tuple[list[str], list]:
    """Sentences that ask for an output capacitor, with their citations."""
    asked, cites = [], []
    for row in [*sheet.pins, *sheet.requirements]:
        for sentence in re.split(r"(?<=[.;])\s+", row.requirement) if row.cite else []:
            if not _OUTPUT_CAP.search(f"{row.name}: {sentence}"):
                continue
            if _NOT_NEEDED.search(sentence):
                return [], []
            if re.search(r"\bif\b", sentence, re.IGNORECASE):
                continue
            if _MUST.search(sentence) or _SHOULD.search(sentence):
                asked.append(sentence)
                cites.append(row.cite)
    return asked, list({(x.page, x.quote): x for x in cites}.values())


@rule("output-capacitor-missing", "Regulator has no output capacitor", "error", ["facts"])
def output_capacitor_missing(c: Circuit):
    for part in c.of_kind("U", "Q"):
        sheet = c.facts.get(part.ref)
        asked, cites = _output_cap_need(sheet) if sheet else ([], [])
        nets = sorted(n for n in _outputs(c, part) if len(c.on(n)) > 1) if asked else []
        if not nets or any(decouplers(c, n) for n in nets):
            continue
        if any(c.kind(p) not in KNOWN_KINDS for n in nets for p, _ in c.on(n)):
            continue
        net = nets[0]
        absent = sorted(
            {p.ref for n in nets for p, _ in c.on_with_dnp(n) if p.dnp and c.kind(p) == "C"}
        )
        note = f" {', '.join(absent)} would do it but is marked DNP." if absent else ""
        text = " ".join(asked)
        sizes, ground = set(_MICROFARADS.findall(text)), c.ground_net(part)
        fix = None
        if len(sizes) == 1 and len(nets) == 1 and ground and not absent:
            value = f"{float(min(sizes)):g}uF"
            fix = Fix(
                summary=f"Add {value} from {net} to {ground}",
                edits=[c.new_part("C", value, net, ground)],
            )
        switching = any(c.neighbours(c.net(part, p), "L") for p in _named(c, part, _SWITCH))
        yield Hit(
            title=f"{part.ref} has no output capacitor on {net}",
            detail=f'The datasheet asks for one: "{text[:240]}". Without it the output can '
            f"oscillate or carry large ripple.{note}",
            locations=[at(part, p, net) for p in part.pins if c.net(part, p) == net] or [at(part)],
            evidence=[c.cite_net(net), *cites],
            confidence=0.85,
            severity="error" if switching or _MUST.search(text) else "warning",
            fix=fix,
        )
