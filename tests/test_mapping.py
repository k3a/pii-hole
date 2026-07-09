from piihole.mapping import TOKEN_RE, TokenVault


def test_same_value_same_token():
    vault = TokenVault()
    t1 = vault.tokenize("jean.dupont@example.com", "EMAIL_ADDRESS")
    t2 = vault.tokenize("jean.dupont@example.com", "EMAIL_ADDRESS")
    assert t1 == t2 == "[EMAIL_1]"


def test_counters_are_per_label():
    vault = TokenVault()
    assert vault.tokenize("Jean Dupont", "PERSON") == "[PERSON_1]"
    assert vault.tokenize("a@b.fr", "EMAIL_ADDRESS") == "[EMAIL_1]"
    assert vault.tokenize("Marie Curie", "PERSON") == "[PERSON_2]"


def test_resolve_and_detokenize():
    vault = TokenVault()
    token = vault.tokenize("192.168.1.12", "IP_ADDRESS")
    assert vault.resolve(token) == "192.168.1.12"
    assert vault.resolve("[IP_99]") is None
    text = f"ping {token} then {token} again, keep [IP_99] as is"
    assert vault.detokenize(text) == (
        "ping 192.168.1.12 then 192.168.1.12 again, keep [IP_99] as is"
    )


def test_token_re_matches_all_labels():
    for label in ("PERSON", "EMAIL", "PHONE", "IP", "IBAN", "CARD", "SECRET"):
        assert TOKEN_RE.fullmatch(f"[{label}_12]")
    assert not TOKEN_RE.fullmatch("[FOO_1]")
    assert not TOKEN_RE.fullmatch("[PERSON_]")
