from __future__ import annotations

import logging
import sys


# Run as a child process, so a hostile or huge PDF can be killed.
def main(source: str, target: str, numbers: list[int]) -> None:
    from pypdf import PdfReader, PdfWriter

    logging.disable(logging.CRITICAL)
    reader = PdfReader(source)
    if reader.is_encrypted:
        reader.decrypt("")
    writer = PdfWriter()
    for number in numbers:
        page = writer.add_page(reader.pages[number - 1])
        page.pop("/Annots", None)
        page.pop("/AA", None)
    writer.write(target)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], [int(n) for n in sys.argv[3:]])
