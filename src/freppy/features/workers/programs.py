from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass

from ...review.worker import _SESSION_ENV, _SESSION_PREFIXES
from .codex import child_env

READ_ON = "2026-12-30"


@dataclass(frozen=True)
class Program:
    """A command line tool of a maker, that the user installs and signs in to.

    `sign_in` is the whole command. `needs` are options without which a call would not be safe.
    `off` is the reason why freppy does not use it.
    """

    worker: str
    title: str
    through: str
    exe: str
    install_page: str
    install: str
    terms: str
    terms_page: str
    sign_in: tuple[str, ...] = ()
    help_args: tuple[str, ...] = ("--help",)
    needs: tuple[str, ...] = ()
    off: str = ""


PROGRAMS = {
    p.worker: p
    for p in (
        Program(
            worker="codex-cli",
            title="ChatGPT account",
            through="Through the Codex CLI",
            exe="codex",
            sign_in=("codex", "login"),
            help_args=("exec", "--help"),
            needs=("--ephemeral", "--ignore-user-config", "--ignore-rules", "--output-schema",
                   "--disable"),
            install_page="https://learn.chatgpt.com/docs/codex/cli",
            install="curl -fsSL https://chatgpt.com/codex/install.sh | sh",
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
            needs=("--safe-mode", "--restricted", "--strict-mcp-config", "--setting-sources",
                   "--tools", "--json-schema", "--no-session-persistence"),
            install_page="https://code.claude.com/docs/en/setup",
            install="curl -fsSL https://claude.ai/install.sh | bash",
            terms="Anthropic lets you sign in to its own program with your own plan. It does not "
            "let other products offer that sign-in as theirs or use a plan for their users.",
            terms_page="https://code.claude.com/docs/en/legal-and-compliance",
        ),
        Program(
            worker="agy-cli",
            title="Antigravity",
            through="Through the agy CLI",
            exe="agy",
            install_page="https://antigravity.google/docs/install",
            install="",
            terms="Google allows other programs to call its CLI, but not as a plain model behind "
            "their own agent, and may suspend the account for it.",
            terms_page="https://antigravity.google/terms",
            off="freppy may count as that, so it is switched off.",
        ),
    )
}  # fmt: skip


def view_of(program: Program) -> dict[str, str]:
    """What the page shows about a program besides its state."""
    return {
        "worker": program.worker, "through": program.through,
        "sign_in": " ".join(program.sign_in),
        "install": "" if sys.platform == "win32" else program.install,
        "install_page": program.install_page, "terms": program.terms,
        "terms_page": program.terms_page, "terms_read": READ_ON,
    }  # fmt: skip


def environment(worker: str) -> dict[str, str]:
    if worker == "codex-cli":
        return child_env()
    return {
        k: v
        for k, v in os.environ.items()
        if k not in _SESSION_ENV and not k.startswith(_SESSION_PREFIXES)
    }


def version_in(text: str) -> str | None:
    found = re.search(r"\d+\.\d+(?:\.\d+)?", text)
    return found[0] if found else None
