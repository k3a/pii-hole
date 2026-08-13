from __future__ import annotations

from pathlib import Path

# Terms that a NER model reliably mistakes for a person. Anything that doubles
# as a common first name is left out on purpose (see the allowlist tests): a
# user who wants those spared adds them to their own allowlist file.
BUILTIN_TERMS = frozenset(
    term.casefold()
    for term in (
        "Anthropic",
        "Ansible",
        "Apache",
        "Bash",
        "Behat",
        "Caddy",
        "Certbot",
        "Composer",
        "Container",
        "Claude Code",
        "Cloudflare",
        "Debian",
        "Deployer",
        "Docker",
        "Dockerfile",
        "Doctrine",
        "Elasticsearch",
        "Forgejo",
        "Gitea",
        "GitHub",
        "GitLab",
        "Grafana",
        "Gunicorn",
        "HAProxy",
        "JavaScript",
        "Jellyfin",
        "Kotlin",
        "Kubernetes",
        "Linux",
        "Makefile",
        "Markdown",
        "MySQL",
        "Nextcloud",
        "Nginx",
        "OpenLiteSpeed",
        "PHPUnit",
        "Photoprism",
        "Portainer",
        "PostgreSQL",
        "Presidio",
        "Prometheus",
        "Promtail",
        "PyPI",
        "Python",
        "RabbitMQ",
        "Raspberry Pi",
        "Redis",
        "Skill",
        "spaCy",
        "SQLite",
        "Stack",
        "Stripe",
        "Svelte",
        "SvelteKit",
        "Symfony",
        "Synology",
        "Tailscale",
        "Terraform",
        "Token",
        "Traefik",
        "TypeScript",
        "Ubuntu",
        "Umami",
        "Varnish",
        "Wrangler",
        "WordPress",
        "Zabbix",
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
