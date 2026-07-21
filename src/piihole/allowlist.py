from __future__ import annotations

from pathlib import Path

BUILTIN_TERMS = frozenset(
    term.casefold()
    for term in (
        "Anthropic",
        "Apache",
        "Bash",
        "Claude Code",
        "Cloudflare",
        "Debian",
        "Docker",
        "Dockerfile",
        "GitHub",
        "GitLab",
        "Grafana",
        "JavaScript",
        "Kubernetes",
        "Linux",
        "Makefile",
        "Markdown",
        "MySQL",
        "Nginx",
        "PostgreSQL",
        "Presidio",
        "Prometheus",
        "PyPI",
        "Python",
        "RabbitMQ",
        "Raspberry Pi",
        "Redis",
        "Skill",
        "spaCy",
        "SQLite",
        "Symfony",
        "Tailscale",
        "Token",
        "TypeScript",
        "Ubuntu",
        "Umami",
        "WordPress",
    )
)


def load_allowlist(path: str) -> frozenset[str]:
    file = Path(path).expanduser()
    if not file.is_file():
        return BUILTIN_TERMS
    terms = set(BUILTIN_TERMS)
    for line in file.read_text(encoding="utf-8").splitlines():
        term = line.split("#", 1)[0].strip()
        if term:
            terms.add(term.casefold())
    return frozenset(terms)
