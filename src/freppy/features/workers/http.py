from __future__ import annotations

import asyncio
import functools
import json
from pathlib import Path
from typing import Any

import httpx

from ...models import Usage
from ...review.schema import errors
from ...review.worker import CallFailed, InvalidOutput, Reply, RetryingWorker, _add
from .answers import NotStrict, extract, strict, without_nulls
from .attach import ROOM, with_files
from .settings import Endpoint

MAX_BODY = 8_000_000
BUSY = {429, 500, 502, 503, 504}
WAITS = (1.0, 4.0)
MAX_WAIT = 20.0
MODES = ("json_schema", "json_object", "text")
# A server that counts far fewer tokens than any text of this length has cut the text.
LONG_TEXT, CHARS_PER_TOKEN = 8000, 12
# What each server turned out to accept, so that the next call does not have to find out again.
_known: dict[tuple[str, str], int] = {}


class Refused(Exception):
    def __init__(self, status: int, why: str, after: str = "") -> None:
        super().__init__(why)
        self.status, self.after = status, after


def safe_key(endpoint: Endpoint) -> str | None:
    """The key from the environment. Raises CallFailed if it is missing or would travel openly."""
    if endpoint.key_env is None:
        return None
    key = endpoint.key()
    if key is None:
        raise CallFailed(f"the environment variable {endpoint.key_env} is not set")
    if not key.isascii() or not key.isprintable():
        raise CallFailed(f"the key in {endpoint.key_env} has characters that are not allowed")
    if endpoint.address.startswith("http://") and endpoint.place != "this computer":
        raise CallFailed("a key is only sent over https, or to this computer")
    return key


async def fetch(
    endpoint: Endpoint, method: str, path: str, body: Any = None, *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Any:  # fmt: skip
    """One request to the address that the user saw: no proxy, no redirect, no other host.

    Raises ConnectionError only if nothing was sent.
    """
    key = safe_key(endpoint)
    headers = {"Accept": "application/json", "User-Agent": "freppy"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    def clean(text: str) -> str:
        return text.replace(key, "(key)") if key else text

    raw = bytearray()
    try:
        async with (
            httpx.AsyncClient(
                trust_env=False, follow_redirects=False, transport=transport,
                timeout=httpx.Timeout(endpoint.timeout, connect=10),
            ) as client,
            client.stream(method, endpoint.address + path, json=body, headers=headers) as reply,
        ):  # fmt: skip
            async for chunk in reply.aiter_bytes():
                raw += chunk
                if len(raw) > MAX_BODY:
                    raise CallFailed("the server sent too much")
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise ConnectionError(clean(str(exc)) or type(exc).__name__) from None
    except httpx.HTTPError as exc:
        raise CallFailed(clean(str(exc)) or type(exc).__name__) from None
    text = clean(raw.decode(errors="replace"))
    if reply.is_redirect:
        raise CallFailed("the server points to another address; freppy does not follow it")
    if reply.status_code != 200:
        why = f"the server answered {reply.status_code}: {text[:300]}"
        raise Refused(reply.status_code, why, reply.headers.get("retry-after", ""))
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        raise CallFailed(f"the server did not answer with JSON: {text[:200]}") from None


class HttpWorker(RetryingWorker):
    """Any server that speaks the OpenAI chat protocol. No tools are ever offered to the model."""

    def __init__(
        self, model: str, endpoint: Endpoint, *, retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:  # fmt: skip
        super().__init__(model, timeout=endpoint.timeout, retries=retries)
        self.endpoint = endpoint
        self._transport = transport

    async def _once(
        self, prompt: str, schema: dict[str, Any], system: str, files: list[Path], label: str
    ) -> Reply:
        where = label or "call"
        room = self.endpoint.context * 3 if self.endpoint.context else ROOM
        prompt = await asyncio.to_thread(with_files, prompt, files, room)
        rules = "Answer with one JSON object and nothing else. It must follow this JSON schema:"
        messages = [
            {"role": "system", "content": f"{system}\n\n{rules}\n{json.dumps(schema)}".strip()},
            {"role": "user", "content": prompt},
        ]
        sent: list[Usage] = []

        def spent(last: Usage | None = None) -> Usage:
            return functools.reduce(_add, sent, last or Usage())

        try:
            async with asyncio.timeout(self.timeout):
                body = await self._ask(messages, schema, sent)
        except TimeoutError:
            raise CallFailed(f"{where}: timed out after {self.timeout:g} s", spent()) from None
        except (CallFailed, Refused, ConnectionError) as exc:
            raise CallFailed(f"{where}: {exc}", spent()) from None
        try:
            reply = self._read(body, messages, schema, where)
        except CallFailed as exc:
            raise type(exc)(str(exc), spent(exc.usage)) from None
        return Reply(reply.data, spent(reply.usage))

    async def _ask(
        self, messages: list[dict[str, str]], schema: dict[str, Any], sent: list[Usage]
    ) -> Any:
        """The answer. `sent` gets what each request before it, or without an answer, has used."""
        safe_key(self.endpoint)
        size = sum(len(m["content"]) for m in messages)
        known = (self.endpoint.address, self.model)
        mode = _known.get(known, 0)
        try:
            shape = strict(schema)
        except NotStrict:
            shape, mode = None, max(mode, 1)
        waits = iter(WAITS)
        while True:
            body: dict[str, Any] = {"model": self.model, "messages": messages, "stream": False}
            if MODES[mode] == "json_schema":
                form = {"name": "answer", "strict": True, "schema": shape}
                body["response_format"] = {"type": "json_schema", "json_schema": form}
            elif MODES[mode] == "json_object":
                body["response_format"] = {"type": "json_object"}
            # Counted before it ends, because a time-out leaves no other trace of it.
            sent.append(Usage(input_tokens=size // 3 + 1, calls=1, unpriced=1))
            try:
                reply = await fetch(
                    self.endpoint, "POST", "/chat/completions", body, transport=self._transport
                )
            except ConnectionError:
                sent.pop()
                raise
            except Refused as exc:
                free = self.endpoint.priced and exc.status < 500
                sent[-1] = Usage(calls=1, unpriced=0 if free else 1)
                if exc.status in (400, 422) and mode + 1 < len(MODES):
                    mode += 1
                    continue
                wait = next(waits, None)
                if exc.status not in BUSY or wait is None:
                    raise
                asked = exc.after if exc.after.isdecimal() and len(exc.after) < 6 else "0"
                if float(asked) > MAX_WAIT:
                    raise
                await asyncio.sleep(max(wait, float(asked)))
            else:
                if shape is not None:
                    _known[known] = mode
                sent.pop()
                return reply

    def _usage(self, body: dict[str, Any], sent: int, said: str) -> Usage:
        told = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        counts = [told.get("prompt_tokens"), told.get("completion_tokens")]
        known = all(type(n) is int and n > 0 for n in counts)
        if not known:
            # A server that does not count must not make a token limit useless.
            counts = [sent // 3 + 1, len(said) // 3 + 1]
        usage = Usage(input_tokens=counts[0], output_tokens=counts[1], calls=1)
        if known and self.endpoint.priced:
            price = counts[0] * self.endpoint.price_in + counts[1] * self.endpoint.price_out
            return usage.model_copy(update={"cost_usd": price / 1e6})
        return usage.model_copy(update={"unpriced": 1})

    def _read(
        self, body: Any, messages: list[dict[str, str]], schema: dict[str, Any], where: str
    ) -> Reply:
        sent = sum(len(m["content"]) for m in messages)
        try:
            choice = body["choices"][0]
            message = choice["message"]
            said = message.get("content") or ""
            if not isinstance(said, str):
                raise TypeError
        except (KeyError, IndexError, TypeError, AttributeError):
            lost = Usage(input_tokens=sent // 3 + 1, calls=1, unpriced=1)
            raise CallFailed(f"{where}: the server's answer has no message", lost) from None
        usage = self._usage(body, sent, said)
        if message.get("tool_calls") or message.get("function_call"):
            raise InvalidOutput(f"{where}: the reply asks for a tool, and there are none", usage)
        if sent > LONG_TEXT and usage.input_tokens < sent / CHARS_PER_TOKEN:
            raise CallFailed(
                f"{where}: the server read only {usage.input_tokens} tokens of a text of {sent} "
                "characters. Raise the context length of the model",
                usage,
            )
        data = extract(said, schema)
        if data is None:
            cut = choice.get("finish_reason") == "length"
            why = "the reply was cut off" if cut else "the reply is not a JSON object"
            raise InvalidOutput(f"{where}: {why}", usage)
        data = without_nulls(data, schema)
        if problems := errors(data, schema):
            raise InvalidOutput(f"{where}: {'; '.join(problems[:5])}", usage)
        return Reply(data, usage)
