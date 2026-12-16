from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    upstream: str = "https://api.anthropic.com"
    openai_upstream: str = "https://api.openai.com"
    host: str = "127.0.0.1"
    port: int = 8055
    strict: bool = False
    db_path: str = "./piihole.db"
    retention_days: int = 30
    detection_timeout: float = 2.0
    allowlist_path: str = "~/.config/piihole/allowlist.txt"
    banlist_path: str = "~/.config/piihole/banlist"
    keyvalue_secrets: bool = False
    keyvalue_min_length: int = 0
    keyvalue_min_entropy: float = 0.0
    keyvalue_mask_placeholders: bool = False
    disabled_detectors: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "[::1]")
    allowed_cidrs: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            upstream=os.getenv("PIIHOLE_UPSTREAM", cls.upstream),
            openai_upstream=os.getenv("PIIHOLE_OPENAI_UPSTREAM", cls.openai_upstream),
            host=os.getenv("PIIHOLE_HOST", cls.host),
            port=int(os.getenv("PIIHOLE_PORT", str(cls.port))),
            strict=os.getenv("PIIHOLE_STRICT", "0") == "1",
            db_path=os.getenv("PIIHOLE_DB_PATH", cls.db_path),
            retention_days=int(os.getenv("PIIHOLE_RETENTION_DAYS", str(cls.retention_days))),
            detection_timeout=float(
                os.getenv("PIIHOLE_DETECTION_TIMEOUT", str(cls.detection_timeout))
            ),
            allowlist_path=os.getenv("PIIHOLE_ALLOWLIST", cls.allowlist_path),
            banlist_path=os.getenv("PIIHOLE_BANLIST", cls.banlist_path),
            keyvalue_secrets=os.getenv("PIIHOLE_KEYVALUE", "0") == "1",
            keyvalue_min_length=int(
                os.getenv("PIIHOLE_KEYVALUE_MIN_LENGTH", str(cls.keyvalue_min_length))
            ),
            keyvalue_min_entropy=float(
                os.getenv("PIIHOLE_KEYVALUE_MIN_ENTROPY", str(cls.keyvalue_min_entropy))
            ),
            keyvalue_mask_placeholders=os.getenv("PIIHOLE_KEYVALUE_PLACEHOLDERS", "0")
            == "1",
            disabled_detectors=tuple(
                name.strip().upper()
                for name in os.getenv("PIIHOLE_DISABLED_DETECTORS", "").split(",")
                if name.strip()
            ),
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
