from __future__ import annotations

import re

BOUNDARY = re.compile(
    r"""multipart/form-data\s*;\s*boundary=(?:"([^"\r\n]{1,70})"|([^\s";,]{1,70}))""", re.IGNORECASE
)
DISPOSITION = re.compile(r"content-disposition:\s*form-data\s*;(.*)", re.IGNORECASE)
FILENAME = re.compile(r';\s*filename="([^"]*)"')


def parse_files(content_type: str, body: bytes, max_files: int) -> list[tuple[str, bytes]]:
    """File names and contents of a form; every part must be a file."""
    match = BOUNDARY.fullmatch(content_type.strip())
    if not match:
        raise ValueError("the form has no valid boundary")
    mark = b"\r\n--" + (match[1] or match[2]).encode("latin-1")
    first, *parts = (b"\r\n" + body).split(mark, max_files + 2)
    if first.strip() or not parts or parts[-1].strip() != b"--":
        raise ValueError(f"the form is incomplete or has more than {max_files} files")
    files = []
    for part in parts[:-1]:
        head, split, content = part.partition(b"\r\n\r\n")
        lines = head.decode("utf-8", "replace").split("\r\n")
        found = [m[1] for line in lines if (m := DISPOSITION.fullmatch(line))]
        name = FILENAME.search(";" + found[0]) if len(found) == 1 else None
        if not split or not name:
            raise ValueError("every part of the form must be a file")
        files.append((name[1], content))
    return files
