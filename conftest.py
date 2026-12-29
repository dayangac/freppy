import os
import shutil
import tempfile

import pytest

_OWNED = None

# Set at import, so xdist workers inherit one shared folder from the controller.
if "PYTEST_XDIST_WORKER" not in os.environ:
    _OWNED = tempfile.mkdtemp(prefix="freppy-tests-")
    os.environ["FREPPY_CACHE"] = _OWNED


@pytest.hookimpl(trylast=True)
def pytest_unconfigure() -> None:
    if _OWNED:
        shutil.rmtree(_OWNED, ignore_errors=True)
