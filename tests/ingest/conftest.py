from pathlib import Path

import pytest

from freppy.ingest.errors import KicadCliMissing
from freppy.ingest.kicad_cli import find_kicad_cli

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def tiny() -> Path:
    try:
        find_kicad_cli()
    except KicadCliMissing:
        pytest.skip("kicad-cli is not installed")
    return FIXTURES / "tiny"


@pytest.fixture
def tiny_board() -> str:
    return (FIXTURES / "tiny" / "tiny.kicad_pcb").read_text()


@pytest.fixture
def circuit() -> Path:
    return FIXTURES / "divider.circuit.json"
