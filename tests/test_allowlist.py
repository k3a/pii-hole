from piihole.allowlist import BUILTIN_TERMS, load_allowlist


def test_missing_file_returns_builtin_terms(tmp_path):
    terms = load_allowlist(str(tmp_path / "absent.txt"))
    assert terms == BUILTIN_TERMS


def test_user_file_merges_with_builtin(tmp_path):
    f = tmp_path / "allowlist.txt"
    f.write_text("Hugo\n\n# commentaire\n  Mon Terme  \n", encoding="utf-8")
    terms = load_allowlist(str(f))
    assert "hugo" in terms
    assert "mon terme" in terms
    assert BUILTIN_TERMS <= terms


def test_inline_comments_are_stripped(tmp_path):
    f = tmp_path / "allowlist.txt"
    f.write_text("Claude  # prénom assumé\n", encoding="utf-8")
    assert "claude" in load_allowlist(str(f))


def test_terms_are_casefolded(tmp_path):
    f = tmp_path / "allowlist.txt"
    f.write_text("HUGO\n", encoding="utf-8")
    assert "hugo" in load_allowlist(str(f))


def test_builtin_terms_are_casefolded():
    assert all(t == t.casefold() for t in BUILTIN_TERMS)


def test_builtin_contains_known_tech_terms():
    assert {"docker", "token", "skill", "claude code"} <= BUILTIN_TERMS


def test_builtin_excludes_first_name_collisions():
    assert "hugo" not in BUILTIN_TERMS
    assert "claude" not in BUILTIN_TERMS


def test_builtin_contains_infra_terms():
    assert {
        "forgejo",
        "varnish",
        "elasticsearch",
        "promtail",
        "traefik",
        "gunicorn",
        "synology",
        "composer",
        "phpunit",
        "wrangler",
    } <= BUILTIN_TERMS


def test_builtin_contains_generic_technical_nouns():
    assert {"stack", "container", "deployer", "photoprism"} <= BUILTIN_TERMS


def test_builtin_infra_terms_avoid_first_names():
    for term in ("loki", "kuma", "mona", "iris", "alice", "victoria"):
        assert term not in BUILTIN_TERMS
