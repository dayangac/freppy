from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ..errors import ConvertError

_HEAD = re.compile(r"^\s*<\?xml[^>]*\?>")


def parse(content: str | bytes) -> ET.Element:
    """XML from anyone. Entities are refused, because they can read files or fill the memory."""
    if isinstance(content, bytes):
        try:
            content = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ConvertError("the file is not UTF-8 text") from None
    if re.search(r"<!ENTITY", content, re.IGNORECASE) or re.search(r"<!DOCTYPE[^>]*\[", content):
        raise ConvertError("the file defines XML entities, which are not allowed")
    try:
        return ET.fromstring(_HEAD.sub("", content))
    except (ET.ParseError, ValueError, RecursionError) as e:
        raise ConvertError(f"the file is not valid XML: {e}") from None
