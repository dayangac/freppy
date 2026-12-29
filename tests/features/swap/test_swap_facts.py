import pytest

from freppy.features.swap.facts import of_library, of_value, size_of, typed, usual_watts


def numbers(traits):
    return {k: f.value for k, f in traits.items()}


def test_typed_facts():
    got = numbers(
        typed("supply 2.7-5.5V, 1A, 0.25 W, 1%, X7R, dropout 300mV, load 18pF; gate 2.5V")
    )
    assert got == {
        "low": 2.7, "high": 5.5, "amps": 1, "watts": 0.25, "tolerance": 1, "dielectric": "X7R",
        "dropout": 0.3, "load": 18, "gate": 2.5,
    }  # fmt: skip
    assert numbers(typed("1/4W, NP0, 25V")) == {"watts": 0.25, "dielectric": "C0G", "volts": 25}
    assert typed(None) == {}


@pytest.mark.parametrize("text", ["fits", "25V, 16V", "supply 5-3V", "25", "1A please", "-5V"])
def test_what_is_not_understood_is_refused(text):
    with pytest.raises(ValueError):
        typed(text)


@pytest.mark.parametrize(
    ("kind", "text", "want"),
    [
        (
            "C",
            "100n X7R 16V 10%",
            {"main": 1e-7, "dielectric": "X7R", "volts": 16, "tolerance": 10},
        ),
        ("R", "10k 1% 1/8W", {"main": 1e4, "tolerance": 1, "watts": 0.125}),
        ("R", "4k7", {"main": 4700}),
        ("D", "Red LED", {"colour": "red"}),
        # Two voltages are none, because nobody knows which one counts.
        ("C", "10u 16V 4V", {"main": 1e-5}),
        ("X", "16MHz", {"main": 16e6}),
    ],
)
def test_what_a_value_says(kind, text, want):
    assert numbers(of_value(kind, text, "")) == pytest.approx(want)


@pytest.mark.parametrize(
    ("library", "text", "want"),
    [
        ("Regulator_Linear", "1A Low Dropout regulator, positive, 3.3V fixed output, SOT-223", {"type": "positive", "amps": 1, "out": 3.3}),
        ("Regulator_Linear", "1A 20V Fixed LDO Linear Regulator, 3.3V, SOT-223", {"type": "positive", "amps": 1}),
        ("Regulator_Linear", "1.5A 35V Adjustable Linear Regulator, TO-252", {"type": "positive", "amps": 1.5}),
        ("Transistor_FET", "0.115A Id, 60V Vds, N-Channel MOSFET, SOT-23", {"type": "N-channel", "amps": 0.115, "volts": 60}),
        ("Transistor_FET", "Dual NMOS transistor, 6 pin package", {}),
        ("Transistor_BJT", "Digital NPN Transistor, 1k/10k, SOT-23", {"type": "digital NPN"}),
        ("Diode", "300mW Double Zener Diode, SOT-23", {}),
        ("Diode", "75V 0.15A Fast Switching Diode, SOD-123", {"type": "switching", "volts": 75, "amps": 0.15}),
    ],
)  # fmt: skip
def test_what_the_library_says(library, text, want):
    assert numbers(of_library(library, text)) == want


def test_the_metric_size_is_not_taken_for_the_inch_size():
    assert size_of("Resistor_SMD:R_0201_0603Metric") == "0201"
    assert size_of("Resistor_SMD:R_0603_1608Metric_Pad0.98x0.95mm_HandSolder") == "0603"
    assert usual_watts("project:Odd") is None
