from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator

from ...models import Model, ModelJob, WorkerChoice

VARIABLE = "FREPPY_CONFIG"
HTTP = "http:"
ENDPOINT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")

Place = Literal["this computer", "your network", "internet"]


def config_file() -> Path:
    """Settings of the user. Never in a workspace, because its files may come from strangers."""
    if chosen := os.environ.get(VARIABLE):
        return Path(chosen).expanduser().absolute() / "workers.json"
    return Path.home() / ".config" / "freppy" / "workers.json"


def place_of(address: str) -> Place:
    host = urlsplit(address).hostname or ""
    if host == "localhost":
        return "this computer"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "your network" if host.endswith(".local") else "internet"
    if ip.is_loopback:
        return "this computer"
    return "your network" if ip.is_private or ip.is_link_local else "internet"


class Endpoint(Model):
    """Prices are USD per million tokens, as the user knows them; None means unknown.

    `context` is how many tokens the model takes; long datasheets are cut to fit it.
    """

    address: str = Field(max_length=500)
    key_env: str | None = None
    price_in: float | None = Field(None, ge=0, le=10_000)
    price_out: float | None = Field(None, ge=0, le=10_000)
    context: int | None = Field(None, ge=2000, le=10_000_000)
    timeout: float = Field(600, ge=5, le=7200)

    @field_validator("address")
    @classmethod
    def _address(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if re.search(r"[\s\x00-\x1f\x7f\\]", value):
            raise ValueError("the address has characters that are not allowed")
        parts = urlsplit(value)
        _ = parts.port
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("the address must start with http:// or https://")
        if "@" in parts.netloc or parts.query or parts.fragment:
            raise ValueError("the address must not hold a user, a key or a query")
        return value

    @field_validator("key_env")
    @classmethod
    def _key_env(cls, value: str | None) -> str | None:
        if value and not ENV_NAME.fullmatch(value):
            raise ValueError("give the name of an environment variable, never the key itself")
        return value or None

    def key(self) -> str | None:
        return os.environ.get(self.key_env, "").strip() or None if self.key_env else None

    @property
    def priced(self) -> bool:
        return self.price_in is not None and self.price_out is not None

    @property
    def place(self) -> Place:
        return place_of(self.address)


class Settings(Model):
    """`default` does every job that `jobs` does not name.

    `antigravity` is the user's word that freppy may use their Antigravity account.
    """

    default: WorkerChoice | None = None
    jobs: dict[ModelJob, WorkerChoice] = Field({})
    endpoints: dict[str, Endpoint] = Field({})
    max_calls: int | None = Field(None, ge=1, le=1_000_000)
    max_tokens: int | None = Field(None, ge=1)
    antigravity: bool = False

    @field_validator("endpoints")
    @classmethod
    def _names(cls, value: dict[str, Endpoint]) -> dict[str, Endpoint]:
        for name in value:
            if not ENDPOINT_NAME.fullmatch(name):
                raise ValueError("a name has only small letters, digits and dashes")
        return value


def load_settings() -> Settings:
    path = config_file()
    try:
        return Settings.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Settings()
    except (OSError, ValidationError) as exc:
        # Falling back to a default could send a design to a model that the user did not choose.
        why = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else exc
        raise ValueError(f"the model settings in {path} cannot be used: {why}") from None


def revision_of(settings: Settings) -> str:
    """What tells one state of the settings from another."""
    return hashlib.sha256(settings.model_dump_json().encode()).hexdigest()[:16]


def save_settings(settings: Settings) -> None:
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(settings.model_dump(exclude_defaults=True), indent=1)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".workers-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text + "\n")
        os.replace(name, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)
        raise
