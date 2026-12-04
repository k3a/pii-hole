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


def test_entity_type_is_tracked_per_token():
    vault = TokenVault()
    token = vault.tokenize("jean.dupont@example.com", "EMAIL_ADDRESS")
    assert vault.entity_type(token) == "EMAIL_ADDRESS"
    assert vault.entity_type("[EMAIL_99]") is None


def test_detokenize_reports_each_restoration():
    vault = TokenVault()
    token = vault.tokenize("Jean Dupont", "PERSON")
    hits = []
    out = vault.detokenize(
        f"salut {token} et {token}, pas [PERSON_99]",
        lambda t, v: hits.append((t, v)),
    )
    assert out == "salut Jean Dupont et Jean Dupont, pas [PERSON_99]"
    assert hits == [(token, "Jean Dupont"), (token, "Jean Dupont")]


def test_token_re_matches_all_labels():
    for label in ("PERSON", "EMAIL", "PHONE", "IP", "IBAN", "CARD", "SECRET"):
        assert TOKEN_RE.fullmatch(f"[{label}_12]")
    assert TOKEN_RE.fullmatch("[CUSTOMER_ID_12]")
    assert not TOKEN_RE.fullmatch("[foo_1]")
    assert not TOKEN_RE.fullmatch("[FOO]")
    assert not TOKEN_RE.fullmatch("[PERSON_]")


def test_load_resumes_counters_and_resolves():
    vault = TokenVault()
    vault.load([("[PERSON_3]", "Jean Dupont", "PERSON")])
    assert vault.resolve("[PERSON_3]") == "Jean Dupont"
    assert vault.tokenize("Jean Dupont", "PERSON") == "[PERSON_3]"
    assert vault.tokenize("Marie Curie", "PERSON") == "[PERSON_4]"


def test_drain_dirty_covers_new_and_reused_tokens_once():
    vault = TokenVault()
    vault.tokenize("a@b.fr", "EMAIL_ADDRESS")
    assert vault.drain_dirty() == [("[EMAIL_1]", "a@b.fr", "EMAIL_ADDRESS")]
    assert vault.drain_dirty() == []
    vault.tokenize("a@b.fr", "EMAIL_ADDRESS")
    assert len(vault.drain_dirty()) == 1


def test_forget_drops_token_but_keeps_counter():
    vault = TokenVault()
    token = vault.tokenize("a@b.fr", "EMAIL_ADDRESS")
    vault.forget([token])
    assert vault.resolve(token) is None
    assert vault.tokenize("a@b.fr", "EMAIL_ADDRESS") == "[EMAIL_2]"
