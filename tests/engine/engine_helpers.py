import asyncio
from types import SimpleNamespace

from freppy.engine import Modules
from freppy.interfaces import WorkerError
from freppy.models import (
    Cite,
    Design,
    EditOp,
    Finding,
    FindingStatus,
    Fix,
    Location,
    Net,
    Node,
    Part,
    PartFacts,
    Pin,
    Usage,
)


def design(en=None, value="10k"):
    parts = [
        Part(
            ref="U1",
            value="REG",
            pins=[
                Pin(number="1", name="VCC", net="VCC"),
                Pin(number="2", name="GND", net="GND"),
                Pin(number="3", name="EN", net=en),
            ],
        ),
        Part(ref="R1", value=value, pins=[Pin(number="1", net="VCC"), Pin(number="2", net="GND")]),
    ]
    return make_nets(Design(name="tiny", format="kicad", source="tiny.kicad_sch", parts=parts))


def make_nets(d):
    nets = {}
    for part in d.parts:
        for pin in part.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append(Node(ref=part.ref, pin=pin.number))
    d.nets = [Net(name=n, nodes=nodes) for n, nodes in nets.items()]
    return d


def apply_edits(d, edits):
    d = d.model_copy(deep=True)
    for e in edits:
        part = d.part(e.ref)
        if e.op == "connect":
            part.pin(e.pin).net = e.net
        elif e.op == "set_value":
            part.value = e.value
        elif e.op == "disconnect":
            part.pin(e.pin).net = None
        elif e.op == "add_part":
            d.parts.append(e.part.model_copy(deep=True))
        elif e.op == "remove_part":
            d.parts.remove(part)
        else:
            raise ValueError(f"unsupported {e.op}")
    return make_nets(d)


def connect(net="VCC", summary="Tie EN high"):
    return Fix(summary=summary, edits=[EditOp(op="connect", ref="U1", pin="3", net=net)])


def set_value(value):
    return Fix(summary=f"R1 to {value}", edits=[EditOp(op="set_value", ref="R1", value=value)])


def floating(fix=None, severity="error"):
    return Finding(
        id="en-floating",
        rule="en-floating",
        severity=severity,
        title="EN floats",
        detail="U1 EN has no net.",
        locations=[Location(ref="U1", pin="3")],
        fix=fix,
    )


def claim(id_="m1", severity="error", fix=None, title="R1 is too small"):
    return Finding(
        id=id_,
        rule="model",
        severity=severity,
        title=title,
        detail="The datasheet asks for 100k.",
        locations=[Location(ref="R1")],
        evidence=[Cite(source="reg.pdf", page=7, quote="use 100k")],
        origin="review",
        fix=fix,
    )


def one_page_pdf(text):
    """A minimal PDF with one line of text."""
    page = b"/Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R"
    draw = f"BT /F1 10 Tf 50 780 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< %s /Resources << /Font << /F1 5 0 R >> >> >>" % page,
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(draw), draw),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, obj)
    table = b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + (
        b"xref\n0 6\n0000000000 65535 f \n%strailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
        % (table, len(out))
    )


class Worker:
    """Replies {} at a set price; `block` labels wait until the event is set."""

    def __init__(self, cost=0.0):
        self.cost, self.calls, self.running, self.peak = cost, [], 0, 0
        self.prices = {}
        self.block = {}
        self.fail = set()
        self.cancelled = []

    async def run(self, prompt, schema, *, system="", files=None, label=""):
        self.calls.append(label)
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await asyncio.sleep(0)
            if label in self.block:
                await self.block[label].wait()
            if label in self.fail:
                raise WorkerError(f"{label} broke")
            price = self.prices.get(label.split()[0] if label else "", self.cost)
            return SimpleNamespace(data={}, usage=Usage(cost_usd=price, calls=1))
        except asyncio.CancelledError:
            self.cancelled.append(label)
            raise
        finally:
            self.running -= 1


class World:
    """Fake sibling modules with switches for each behaviour under test."""

    def __init__(self, **kw):
        self.worker = Worker(kw.pop("cost", 0.0))
        self.design = design()
        self.native = []
        self.claims = []
        self.check_fix = None
        self.proposals = []
        self.confirm = lambda d, f: d.part("R1").value != "100k"
        self.silent = lambda d: ()
        self.extra_checks = lambda d: []
        self.counts = {}
        self.asked = []
        self.raises = {}
        self.proof = "datasheet"
        for k, v in kw.items():
            setattr(self, k, v)

    def _count(self, name):
        self.counts[name] = self.counts.get(name, 0) + 1
        if name in self.raises:
            raise self.raises[name]

    def load(self, path):
        self._count("load")
        return self.design.model_copy(deep=True)

    def native_checks(self, path):
        self._count("native")
        return self.native

    async def gather_facts(self, d, worker, cache):
        self._count("facts")
        await worker.run("", {}, label="facts")
        return {"U1": PartFacts(mpn="REG", source="reg.pdf")}

    def run_checks(self, d, facts):
        self._count("checks")
        found = self.extra_checks(d)
        if d.part("U1") and d.part("U1").pin("3").net is None:
            found = [floating(self.check_fix), *found]
        return found

    async def review(self, d, facts, worker):
        self._count("review")
        await worker.run("", {}, label="review")
        return self.claims

    def quoted(self, findings):
        """What the claims' own quotes prove, for which no model is asked."""
        self._count("quoted")
        if "verify" in self.raises:
            raise self.raises["verify"]
        note = {"proof": self.proof, "verdict": "The verifier was not asked."}
        return [f.model_copy(update=note) for f in findings]

    async def verify(self, d, facts, findings, worker):
        if worker is None:
            return self.quoted(findings)
        self._count("verify")
        out = []
        for f in findings:
            await worker.run("", {}, label=f"verify {f.id}")
            if f.id not in self.silent(d):
                status = "open" if self.confirm(d, f) else "dismissed"
                known = {"status": FindingStatus(status), "proof": self.proof}
                out.append(f.model_copy(update=known))
        return out

    async def propose_fix(self, d, facts, finding, worker):
        self._count("propose")
        self.asked.append(finding)
        await worker.run("", {}, label=f"fix {finding.id}")
        return self.proposals.pop(0) if self.proposals else None

    def modules(self):
        return Modules(
            load=self.load,
            native_checks=self.native_checks,
            apply_edits=apply_edits,
            run_checks=self.run_checks,
            gather_facts=self.gather_facts,
            review=self.review,
            verify=self.verify,
            propose_fix=self.propose_fix,
            facts_notes=lambda d, facts, cache: ["U1: no datasheet facts <b>"],
            is_unverified=lambda f: "unverified" in f.detail,
            make_worker=lambda config: self.worker,
        )
