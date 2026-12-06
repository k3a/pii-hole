from dataclasses import replace

import pytest

from piihole.config import Settings
from piihole.detector import Detection, Detector
from piihole.mapping import TokenVault


@pytest.fixture(scope="session")
def detector() -> Detector:
    settings = replace(
        Settings.from_env(),
        allowlist_path="/nonexistent/piihole-allowlist.txt",
        banlist_path="/nonexistent/piihole-banlist",
    )
    return Detector(settings)


class FakeDetector:
    def anonymize(self, text: str, vault: TokenVault):
        detections = []
        for value, entity_type in (
            ("jean.dupont@example.com", "EMAIL_ADDRESS"),
            ("Jean Dupont", "PERSON"),
        ):
            if value in text:
                token = vault.tokenize(value, entity_type)
                text = text.replace(value, token)
                detections.append(Detection(value, token, entity_type, "test-rule"))
        return text, detections


class FailingDetector:
    def anonymize(self, text: str, vault: TokenVault):
        raise RuntimeError("boom")


@pytest.fixture
def app_settings(tmp_path) -> Settings:
    return Settings(
        db_path=str(tmp_path / "audit.db"),
        allowed_hosts=("localhost", "127.0.0.1", "[::1]", "testserver"),
    )
