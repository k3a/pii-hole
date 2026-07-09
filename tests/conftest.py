import pytest

from piihole.config import Settings
from piihole.detector import Detector


@pytest.fixture(scope="session")
def detector() -> Detector:
    return Detector(Settings.from_env())
