# Usage: uv run python gui/scripts/serve-build.py <empty folder> <port>   (scripted model replies, real everything else)
import runpy
import sys
from pathlib import Path

import uvicorn

from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.review import FakeWorker
from freppy.server import create_app

rec = runpy.run_path(str(Path(__file__).with_name("record-build.py")))
f = rec["f"]


def worker(_config):
    names = [p["ref"] for p in rec["SPEC"]["parts"]]
    return FakeWorker(f.replies(
        spec=rec["SPEC"], parts=f.picks(names), layout=rec["LAYOUT"],
        netlist=f.netlist(rec["NETS"], no_connect=["U1.PA2", "U1.PA6", "U1.PA7"], currents=rec["CURRENTS"]),
    ))  # fmt: skip


if __name__ == "__main__":
    engine = Engine(Path(sys.argv[1]), modules=Modules(make_worker=worker))
    uvicorn.run(create_app(engine), host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
