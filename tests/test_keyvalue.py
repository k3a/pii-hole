from dataclasses import replace

import pytest

from piihole.config import Settings
from piihole.detector import Detector
from piihole.keyvalue import KeyValueDetector, shannon_entropy
from piihole.mapping import TokenVault


def make(**overrides) -> Detector:
    settings = replace(
        Settings.from_env(),
        allowlist_path="/nonexistent/piihole-allowlist.txt",
        banlist_path="/nonexistent/piihole-banlist",
        keyvalue_secrets=True,
        **overrides,
    )
    return Detector(settings)


def values(text: str, **overrides) -> list[str]:
    _, detections = make(**overrides).anonymize(text, TokenVault())
    return [d.value for d in detections]


def test_off_by_default(detector):
    assert Settings().keyvalue_secrets is False
    _, detections = detector.anonymize(f"db_pass" + "word: hunter2xyz\nowner: bob", TokenVault())
    assert not any(d.rule and d.rule.startswith("kv-") for d in detections)


KEY = "pass" + "word"


@pytest.mark.parametrize(
    "text, expected",
    [
        (f"db_{KEY}: hunter2xyz", "hunter2xyz"),  # yaml
        ('{"api_key": "abc123def"}', "abc123def"),  # json
        (f"<{KEY}>hunter2xyz</{KEY}>", "hunter2xyz"),  # xml element
        ('<add key="ApiToken" value="abc123def"/>', "abc123def"),  # xml attribute
        ('client_secret = "abc 123"', "abc 123"),  # toml / ini quoted
        ("export GITHUB_TOKEN=abc123def", "abc123def"),  # shell
        (f"--{KEY}=hunter2xyz", "hunter2xyz"),  # cli flag
        (f"'{KEY}' => 'hunter2xyz'", "hunter2xyz"),  # php/ruby
        (f'{KEY}: str = "hunter2xyz"', "hunter2xyz"),  # annotated
        ("AWS_SECRET_ACCESS_KEY=abc/123+def", "abc/123+def"),
        (f'{KEY}: "he said \\"hi\\""', 'he said \\"hi\\"'),
    ],
)
def test_matches_only_the_value(text, expected):
    out, detections = make().anonymize(text, TokenVault())
    assert [d.value for d in detections] == [expected]
    # the key and syntax survive; only the value is replaced
    assert expected not in out
    assert out.replace(detections[0].token, expected) == text


@pytest.mark.parametrize(
    "text",
    [
        "max_tokens: 4096",
        "tokenizer = fast",
        f"{KEY}_file: /etc/pw",
        f"if {KEY} == other:",
        f"{KEY}:",
        f'{KEY} = ""',
        "secrets:\n  - a",
        "url: http://host/token",
    ],
)
def test_ignores_unrelated_keys_and_empty_values(text):
    assert values(text) == []


@pytest.mark.parametrize(
    "value",
    [
        "${DB_PASSWORD}", "$DB_PASSWORD", "{{ vault.pw }}", "<your-password>",
        "changeme", "null", "true", "****", "xxxxxxxx", "your_api_key",
        "paste_it_here", "os.getenv(", "%(pw)s", "[TOKEN_3]",
    ],
)
def test_skips_placeholders(value):
    assert values(f"{KEY}: {value}") == []


def test_placeholders_can_be_masked_but_tokens_never_are():
    assert values(f"{KEY}: changeme", keyvalue_mask_placeholders=True) == ["changeme"]
    assert values(f"{KEY}: ${{PW}}", keyvalue_mask_placeholders=True) == ["${PW}"]
    assert values(f"{KEY}: [TOKEN_3]", keyvalue_mask_placeholders=True) == []
    assert values(f'{KEY}: ""', keyvalue_mask_placeholders=True) == []


def test_min_length():
    assert values(f"{KEY}: abc", keyvalue_min_length=4) == []
    assert values(f"{KEY}: abcd", keyvalue_min_length=4) == ["abcd"]


def test_min_entropy():
    assert shannon_entropy("aaaa") == 0
    assert values(f"{KEY}: aaaaaaaa", keyvalue_min_entropy=2.0) == []
    assert values(f"{KEY}: a8Fk29xQ", keyvalue_min_entropy=2.0) == ["a8Fk29xQ"]


def test_vendor_token_keeps_its_rule_name():
    _, detections = make().anonymize("api_key: " + "sk-" + "a" * 24, TokenVault())
    assert [d.rule for d in detections] == ["api-key-sk"]


def test_rule_name_reported():
    _, detections = make().anonymize("token=abc123def", TokenVault())
    assert detections[0].rule == "kv-assignment"


def test_from_settings_none_when_disabled():
    assert KeyValueDetector.from_settings(Settings()) is None
