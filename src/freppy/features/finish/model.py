from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ...models import Track, Via


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Options(Model):
    """What to finish. `spacing` is the distance between ground vias in mm."""

    routes: bool = True
    vias: bool = True
    texts: bool = True
    nets: list[str] | None = Field(None, max_length=5000)
    ground: str | None = Field(None, max_length=500)
    spacing: float = Field(5.0, ge=1, le=50)
    under_parts: bool = False
    through_planes: bool = False
    # Also put copper on a side that has none yet.
    both_sides: bool = False
    thinnest: float | None = Field(None, gt=0, le=10)
    seconds: float = Field(180, ge=5, le=1800)


class Pin(Model):
    """One end of a connection. `ref` is empty for a loose piece of track."""

    ref: str
    pin: str
    x: float
    y: float


class Open(Model):
    """One connection that the board lacks."""

    net: str
    a: Pin
    b: Pin


class WayOut(Model):
    """`tried`: a search with this change found a way; otherwise it is only a guess."""

    kind: Literal["thinner", "smaller_via", "layer", "tracks", "part", "room", "loose"]
    text: str
    tried: bool = False


class Shut(Model):
    """Why a connection stayed open. `nets` are those around the place where it is blocked."""

    link: Open
    obstacle: str
    nets: list[str] = []
    refs: list[str] = []
    x: float | None = None
    y: float | None = None
    ways: list[WayOut] = []


class Text(Model):
    ref: str
    why: str
    before: tuple[float, float, float]
    after: tuple[float, float, float] | None = None
    size: float = 1


class Fault(Model):
    severity: str
    kind: str
    text: str
    x: float | None = None
    y: float | None = None


class Judged(Model):
    """KiCad's design rules check of the board as it was and as it is now."""

    before: dict[str, int] = {}
    after: dict[str, int] = {}
    open_before: int = 0
    open_after: int = 0
    new: list[Fault] = []
    new_kinds: list[str] = []
    agrees: bool = True


class Proof(Model):
    """`same` counts the items of the file that are there unchanged."""

    same: int = 0
    tracks: int = 0
    vias: int = 0
    texts: int = 0
    refilled: int = 0


class Strong(Model):
    """The track that a net needs between these pins, because the plan says what current flows."""

    width: float
    amps: float
    pins: list[tuple[str, str]]


class Limits(Model):
    """What the maker of a built board asks for beyond the rules in its file."""

    # None: the copper that is on the board says it.
    one_sided: bool | None = None
    # Tracks have to join every pin, also where a poured area already does.
    by_tracks: bool = False
    strong: dict[str, Strong] = {}
    copper_um: float = 35


class Report(Model):
    name: str
    steps: list[Literal["routes", "vias", "texts"]] = []
    open: list[Open] = []
    left: list[Shut] = []
    tracks: list[Track] = []
    track_vias: list[Via] = []
    ground: str | None = None
    ground_vias: list[Via] = []
    ground_tracks: list[Track] = []
    skipped: dict[str, int] = {}
    texts: list[Text] = []
    length_before: float = 0
    length_after: float = 0
    judged: Judged = Judged()
    proof: Proof = Proof()
    # The only side with copper, if the user may choose to use both.
    side: str = ""
    notes: list[str] = []
    seconds: float = 0
    file: str = ""

    @property
    def closed(self) -> int:
        """Of the connections that were open. `left` also has those that routing cut open."""
        nets = {o.net for o in self.open}
        return len(self.open) - sum(s.link.net in nets for s in self.left)
