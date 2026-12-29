from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx

MAX_BYTES = 40 * 1024 * 1024
FETCH_SECONDS = 60
TEXT_SECONDS = 120
MAX_REDIRECTS = 5
# Vendor sites often refuse unknown clients; this says nothing about the user or project.
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; datasheet-fetch)",
    "Accept": "application/pdf,*/*;q=0.5",
    "Accept-Encoding": "identity",
}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class DatasheetError(Exception):
    pass


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour or ip.teredo or ip in _NAT64:
            return False
    return ip.is_global and not ip.is_multicast


async def _resolve(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise DatasheetError(f"cannot resolve {host}: {e}") from None
    addresses = [str(info[4][0]) for info in infos]
    if not addresses or not all(is_public(a) for a in addresses):
        raise DatasheetError(f"{host} is not a public address")
    return addresses[0]


async def download(url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> bytes:
    return (await get(url, transport=transport))[0]


async def get(url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> tuple[bytes, str]:
    """The body and the final URL after redirects."""
    # Slow to import, and only a download needs it.
    import httpx

    try:
        async with (
            asyncio.timeout(FETCH_SECONDS),
            httpx.AsyncClient(
                transport=transport, trust_env=False, follow_redirects=False, timeout=20
            ) as client,
        ):
            target = httpx.URL(url)
            for _ in range(MAX_REDIRECTS + 1):
                if target.scheme not in ("http", "https") or not target.host:
                    raise DatasheetError("only http and https URLs are allowed")
                port = target.port or (443 if target.scheme == "https" else 80)
                address = await _resolve(target.host, port)
                # Connect to the checked address, so a second DNS answer cannot differ.
                request = client.build_request(
                    "GET",
                    target.copy_with(host=address, userinfo=b"", fragment=None),
                    headers={**_HEADERS, "Host": target.netloc.decode().rpartition("@")[2]},
                    extensions={"sni_hostname": target.raw_host.decode()},
                )
                response = await client.send(request, stream=True)
                try:
                    if response.is_redirect:
                        target = target.join(response.headers["location"])
                        continue
                    if response.status_code != 200:
                        raise DatasheetError(f"HTTP {response.status_code}")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise DatasheetError("file is too large")
                    return bytes(body), str(target)
                finally:
                    await response.aclose()
            raise DatasheetError("too many redirects")
    except TimeoutError:
        raise DatasheetError("download timed out") from None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
        raise DatasheetError(f"download failed: {e}") from None


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def is_pdf(content: bytes) -> bool:
    return b"%PDF-" in content[:1024]


def local_path(source: str, roots: list[Path]) -> Path:
    """Resolve a path from a design file. It may not leave the given roots."""
    text = source.removeprefix("file://").replace("${KIPRJMOD}", ".")
    for root in roots:
        path = (root / text).resolve()
        if path.is_file() and any(path.is_relative_to(r.resolve()) for r in roots):
            return path
    raise DatasheetError("file not found inside the design or cache folder")


def _pdf_path(url: str, cache: Path) -> Path:
    return cache / "pdf" / f"{hashlib.sha256(url.encode()).hexdigest()}.pdf"


def cached_pdf(url: str, cache: Path) -> bytes | None:
    path = _pdf_path(url, cache)
    return path.read_bytes() if path.is_file() else None


def keep_pdf(url: str, content: bytes, cache: Path) -> None:
    write_atomic(_pdf_path(url, cache), content)


async def load_pdf(source: str, roots: list[Path], cache: Path) -> bytes:
    if "://" in source and not source.startswith("file://"):
        if content := cached_pdf(source, cache):
            return content
        content = await download(source)
        if not is_pdf(content):
            raise DatasheetError("the URL did not return a PDF")
        keep_pdf(source, content, cache)
        return content
    path = local_path(source, roots)
    if path.stat().st_size > MAX_BYTES:
        raise DatasheetError("file is too large")
    content = path.read_bytes()
    if not is_pdf(content):
        raise DatasheetError("not a PDF")
    return content


async def _read_pdf(script: str, content: bytes, *args: str) -> tuple[list, bool]:
    """The JSON lines a reader script prints for a PDF, and whether it got to the end."""
    complete = True
    with tempfile.TemporaryDirectory(prefix="datasheet-") as tmp:
        pdf, out = Path(tmp) / "in.pdf", Path(tmp) / "out.jsonl"
        pdf.write_bytes(content)
        with out.open("wb") as sink:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-I", str(Path(__file__).with_name(script)), str(pdf), *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=sink,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=tmp,
            )  # fmt: skip
            try:
                async with asyncio.timeout(TEXT_SECONDS):
                    complete = await proc.wait() == 0
            except TimeoutError:
                complete = False
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await asyncio.shield(proc.wait())
        lines = []
        for line in out.read_text(errors="replace").splitlines():
            try:
                lines.append(json.loads(line))
            except ValueError:
                break
    return lines, complete


async def page_texts(content: bytes, cache: Path) -> dict[int, str]:
    stored = cache / "text" / f"{hashlib.sha256(content).hexdigest()}.json"
    if stored.is_file():
        try:
            return {int(k): str(v) for k, v in json.loads(stored.read_bytes()).items()}
        except (ValueError, AttributeError):
            stored.unlink(missing_ok=True)
    lines, complete = await _read_pdf("pdftext.py", content)
    pages = dict(lines)
    if not any(t.strip() for t in pages.values()):
        raise DatasheetError("no readable text in the PDF")
    if complete:
        write_atomic(stored, json.dumps(pages).encode())
    return pages


async def page_glyphs(content: bytes, numbers: list[int]) -> dict[int, list[list]]:
    """Each character of the pages with its position. Raises DatasheetError if a page fails."""
    lines, complete = await _read_pdf("glyphs.py", content, *map(str, numbers))
    pages = dict(lines)
    if not complete or not all(pages.get(n) for n in numbers):
        raise DatasheetError("the character positions could not be read")
    return pages
