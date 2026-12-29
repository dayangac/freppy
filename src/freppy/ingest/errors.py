from __future__ import annotations


class IngestError(RuntimeError):
    """A design could not be read. The message is safe to show to the user."""


class KicadCliMissing(IngestError):
    pass
