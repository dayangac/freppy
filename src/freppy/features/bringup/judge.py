from __future__ import annotations

import math

from .model import Sheet, Step, Verdict

# freppy's own limits for asking a question, not values from a datasheet.
FAR = 0.10
NEAR_GROUND = 0.3
SHORT_OHMS = 10.0
METER_ERROR = 0.05


def _verdict(step: Step, when: str, text: str, state: str = "outside") -> Verdict:
    return Verdict(state=state, text=text, look=[x for x in step.look if x.when == when])  # type: ignore[arg-type]


def judge(step: Step, value: float) -> Verdict:
    """What a measured value means for one step. Units are those of the step."""
    if step.expect is None:
        raise ValueError("this step takes no value")
    if not math.isfinite(value) or abs(value) > 1e12:
        raise ValueError("this is not a value that can be measured")
    e = step.expect
    if e.unit == "Ω":
        if value < 0:
            raise ValueError("a resistance is not negative")
        if step.group == "resistance" and value < SHORT_OHMS:
            return _verdict(
                step,
                "low",
                f"Below {SHORT_OHMS:g} Ω this can be a short. Do not switch on before you know why.",
            )
        if e.high is not None:
            if value > e.high * (1 + METER_ERROR):
                return _verdict(
                    step,
                    "high",
                    f"Higher than the {e.high:.4g} Ω that the resistors on the board allow.",
                )
            if step.group == "signals" and value < e.high * (1 - METER_ERROR):
                return _verdict(
                    step,
                    "low",
                    f"Lower than the {e.high:.4g} Ω of the resistors on the board.",
                    "far",
                )
            return Verdict(
                state="ok", text="Not higher than the resistors on the board allow, and no short."
            )
        return Verdict(
            state="noted", text="No short to see. What the right value is, is not known."
        )
    if e.low is not None and value < e.low:
        return _verdict(
            step, "low", f"Below {e.low:.4g} {e.unit}, the lowest value from: {e.range_from}."
        )
    if e.high is not None and value > e.high:
        return _verdict(
            step, "high", f"Above {e.high:.4g} {e.unit}, the highest value from: {e.range_from}."
        )
    if e.value is None:
        if e.low is None and e.high is None:
            return Verdict(state="noted", text="Written down. The expected value is not known.")
        return Verdict(state="ok", text=f"Inside the range from: {e.range_from}.")
    band = max(FAR * abs(e.value), NEAR_GROUND if e.unit == "V" else 0.0)
    if abs(value - e.value) > band + 1e-9:
        way = "low" if value < e.value else "high"
        return _verdict(
            step, way,
            f"More than {band:.2g} {e.unit} away from {e.value:.4g} {e.unit}. That limit is freppy's own, not from a datasheet.", "far",
        )  # fmt: skip
    if e.low is None and e.high is None:
        return Verdict(
            state="ok", text=f"Close to {e.value:.4g} {e.unit}. The allowed range is not known."
        )
    return Verdict(
        state="ok",
        text=f"Close to {e.value:.4g} {e.unit} and inside the range from: {e.range_from}.",
    )


def first_problem(sheet: Sheet, values: dict[str, float]) -> str | None:
    """The first step in order whose value is not right: later ones may only follow from it."""
    for step in sheet.steps:
        if step.id in values and judge(step, values[step.id]).state in {"outside", "far"}:
            return step.id
    return None
