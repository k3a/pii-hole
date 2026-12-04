from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    upstream: str = "https://api.anthropic.com"
    host: str = "127.0.0.1"
    port: int = 8055
    strict: bool = False
    db_path: str = "./piihole.db"
    retention_days: int = 30
    mapping_retention_days: int = 90
    languages: tuple[str, ...] = ("fr", "en")
    model_fr: str = "fr_core_news_lg"
    model_en: str = "en_core_web_lg"
    detection_timeout: float = 2.0
    allowlist_path: str = "~/.config/piihole/allowlist.txt"
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "[::1]")
    allowed_cidrs: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            upstream=os.getenv("PIIHOLE_UPSTREAM", cls.upstream),
            host=os.getenv("PIIHOLE_HOST", cls.host),
            port=int(os.getenv("PIIHOLE_PORT", str(cls.port))),
            strict=os.getenv("PIIHOLE_STRICT", "0") == "1",
            db_path=os.getenv("PIIHOLE_DB_PATH", cls.db_path),
            retention_days=int(os.getenv("PIIHOLE_RETENTION_DAYS", str(cls.retention_days))),
            mapping_retention_days=int(
                os.getenv(
                    "PIIHOLE_MAPPING_RETENTION_DAYS", str(cls.mapping_retention_days)
                )
            ),
            languages=tuple(
                lang.strip()
                for lang in os.getenv("PIIHOLE_LANGUAGES", ",".join(cls.languages)).split(",")
                if lang.strip()
            ),
            model_fr=os.getenv("PIIHOLE_MODEL_FR", cls.model_fr),
            model_en=os.getenv("PIIHOLE_MODEL_EN", cls.model_en),
            detection_timeout=float(
                os.getenv("PIIHOLE_DETECTION_TIMEOUT", str(cls.detection_timeout))
            ),
            allowlist_path=os.getenv("PIIHOLE_ALLOWLIST", cls.allowlist_path),
            allowed_hosts=tuple(
                host.strip()
                for host in os.getenv(
                    "PIIHOLE_ALLOWED_HOSTS", ",".join(cls.allowed_hosts)
                ).split(",")
                if host.strip()
            ),
            allowed_cidrs=tuple(
                cidr.strip()
                for cidr in os.getenv("PIIHOLE_ALLOWED_CIDRS", "").split(",")
                if cidr.strip()
            ),
        )
