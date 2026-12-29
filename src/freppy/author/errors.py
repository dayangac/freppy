from __future__ import annotations

from ..models import Finding, Severity


class AuthorStop(RuntimeError):
    """The build cannot go on. `rule` names the reason in the returned finding."""

    def __init__(self, rule: str, title: str, detail: str = "", findings: list[Finding] = ()):
        super().__init__(f"{title}: {detail}" if detail else title)
        self.rule = rule
        self.title = title
        self.detail = detail
        self.findings = list(findings)


def finding(
    rule: str,
    title: str,
    detail: str = "",
    severity: Severity = Severity.error,
    key: str = "",
    **more,
) -> Finding:
    return Finding(
        id=f"{rule}-{key}" if key else rule,
        rule=rule,
        severity=severity,
        title=title,
        detail=detail,
        **more,
    )
