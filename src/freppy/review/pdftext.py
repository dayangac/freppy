from __future__ import annotations

import json
import logging
import sys

MAX_PAGES = 600
MAX_PAGE_CHARS = 30_000


# Run as a child process, so a hostile or huge PDF can be killed.
def main(path: str) -> None:
    from pypdf import PdfReader

    logging.disable(logging.CRITICAL)
    reader = PdfReader(path)
    if reader.is_encrypted:
        reader.decrypt("")
    for number, page in enumerate(reader.pages, 1):
        if number > MAX_PAGES:
            break
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001
            text = ""
        print(json.dumps([number, text[:MAX_PAGE_CHARS]]), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
