from build_helpers import candidate

from freppy.chat.describe import build_brief
from freppy.ingest import NEEDS_REFILLING
from freppy.models import Build, BuildConfig


def test_a_built_board_is_filled_in_its_file_so_no_refill_is_asked_for():
    made = candidate("c1")
    made.design.warnings = [f"{NEEDS_REFILLING} net GND", "something else"]
    build = Build(id="b", spec="a blinky", config=BuildConfig(), created=0, candidates=[made])
    told = build_brief(build, {}, made.design)["board"]["warnings"]
    assert told == ["something else"]
