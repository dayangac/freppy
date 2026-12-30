from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Any

from ...review.worker import _SESSION_ENV, _SESSION_PREFIXES
from .agy import agy_env
from .codex import child_env

READ_ON = "2026-12-30"


# What a program needs to open a browser, or to see that it is on a distant computer.
_BROWSER_ENV = (
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "BROWSER", "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "XDG_DATA_DIRS",
    "SSH_CONNECTION", "SSH_TTY", "WSL_DISTRO_NAME",
)  # fmt: skip


@dataclass(frozen=True)
class Program:
    """A command line tool of a maker, that the user installs and signs in to.

    `sign_in` is the whole command. `sign_in_hosts` are the hosts of the maker's sign-in page, given
    only if that page can finish the sign-in without a code for the terminal. `needs` and `oldest`
    keep out versions with which a call would not be safe. `optional` is off until the user
    switches it on, and `notes` is what they should know before.
    """

    worker: str
    title: str
    through: str
    exe: str
    install_page: str
    install: str
    install_windows: str
    terms: str
    terms_page: str
    sign_in: tuple[str, ...]
    another: tuple[str, ...]
    sign_in_hosts: tuple[str, ...] = ()
    help_args: tuple[str, ...] = ("--help",)
    needs: tuple[str, ...] = ()
    oldest: str = "0"
    optional: bool = False
    notes: tuple[str, ...] = ()


PROGRAMS = {
    p.worker: p
    for p in (
        Program(
            worker="codex-cli",
            title="ChatGPT account",
            through="Through the Codex CLI",
            exe="codex",
            sign_in=("codex", "login"),
            another=("codex logout", "codex login"),
            sign_in_hosts=("auth.openai.com",),
            help_args=("exec", "--help"),
            needs=("--ephemeral", "--ignore-user-config", "--ignore-rules", "--output-schema",
                   "--disable"),
            install_page="https://learn.chatgpt.com/docs/codex/cli",
            install="curl -fsSL https://chatgpt.com/codex/install.sh | sh",
            install_windows="irm https://chatgpt.com/codex/install.ps1 | iex",
            terms="OpenAI lets scripts call the Codex CLI with your sign-in, and advises an API "
            "key for automation. We found no rule for programs like freppy.",
            terms_page="https://learn.chatgpt.com/docs/non-interactive-mode",
        ),
        Program(
            worker="claude-cli",
            title="Claude Code",
            through="Through the claude CLI",
            exe="claude",
            sign_in=("claude", "auth", "login"),
            another=("claude auth logout", "claude auth login"),
            needs=("--safe-mode", "--restricted", "--strict-mcp-config", "--setting-sources",
                   "--tools", "--json-schema", "--no-session-persistence"),
            install_page="https://code.claude.com/docs/en/setup",
            install="curl -fsSL https://claude.ai/install.sh | bash",
            install_windows="irm https://claude.ai/install.ps1 | iex",
            terms="Anthropic lets you sign in to its own program with your own plan. It does not "
            "let other products offer that sign-in as theirs or use a plan for their users.",
            terms_page="https://code.claude.com/docs/en/legal-and-compliance",
        ),
        Program(
            worker="agy-cli",
            title="Antigravity",
            through="Through the agy CLI",
            exe="agy",
            sign_in=("agy", "login"),
            another=("agy logout", "agy login"),
            needs=("--settings", "--agent", "--input-format", "--output-format",
                   "--disable-slash-commands", "--no-server"),
            oldest="1.5.28",
            install_page="https://antigravity.google/docs/getting-started/?tab=cli",
            install="curl -fsSL https://antigravity.google/cli/install.sh | bash",
            install_windows="irm https://antigravity.google/cli/install.ps1 | iex",
            terms="Google lets other programs call its unchanged CLI, but not as a raw model proxy, "
            "and may suspend Antigravity access for that. It does not say which of the two freppy "
            "is, so the account is yours to risk.",
            terms_page="https://antigravity.google/terms",
            optional=True,
            notes=(
                ("On personal plans Google may use and look at what is sent, unless you turn that "
                 "off in agy."),
                ("MCP servers that you added to agy start with it, and freppy cannot stop them. The "
                 "model cannot call them. Your own hooks may run too."),
                ("agy keeps a copy of each task in its own history, and updates itself when you "
                 "use it. freppy asks it not to update during its calls."),
            ),
        ),
    )
}  # fmt: skip

SWITCHED_OFF = "It is off until you switch it on, on the page Integrations."


def view_of(program: Program) -> dict[str, Any]:
    """What the page shows about a program besides its state."""
    windows = sys.platform == "win32"
    return {
        "worker": program.worker, "through": program.through,
        "sign_in": " ".join(program.sign_in), "another": list(program.another),
        "install": program.install_windows if windows else program.install,
        "shell": "PowerShell" if windows else "a terminal",
        "install_page": program.install_page, "terms": program.terms,
        "terms_page": program.terms_page, "terms_read": READ_ON,
        "optional": program.optional, "notes": list(program.notes),
    }  # fmt: skip


def environment(worker: str, *, browser: bool = False) -> dict[str, str]:
    if worker == "claude-cli":
        return {
            k: v
            for k, v in os.environ.items()
            if k not in _SESSION_ENV and not k.startswith(_SESSION_PREFIXES)
        }
    made = child_env() if worker == "codex-cli" else agy_env()
    more = _BROWSER_ENV if browser else ()
    return made | {k: v for k in more if (v := os.environ.get(k)) is not None}


def older(version: str, oldest: str) -> bool:
    def numbers(text: str) -> list[int]:
        return [int(n) for n in text.split(".")]

    return numbers(version) < numbers(oldest)


def version_in(text: str) -> str | None:
    found = re.search(r"\d+\.\d+(?:\.\d+)?", text)
    return found[0] if found else None
