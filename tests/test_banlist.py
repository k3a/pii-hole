from pathlib import Path

import pytest

from piihole.banlist import load_banlist


def write(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="utf-8")


def test_missing_directory_gives_empty_banlist(tmp_path):
    assert load_banlist(str(tmp_path / "absent")) == {}


def test_files_become_types_with_comments_and_blanks_skipped(tmp_path):
    write(tmp_path, "PERSON.txt", "# names\n\nmarie dubois\n  jean-luc  \n")
    write(tmp_path, "customer_id.txt", r"CUST-\d+" + "\n")
    write(tmp_path, "notes.md", "ignored")
    assert load_banlist(str(tmp_path)) == {
        "PERSON": ["marie dubois", "jean-luc"],
        "CUSTOMER_ID": [r"CUST-\d+"],
    }


def test_hash_inside_a_regex_is_not_a_comment(tmp_path):
    write(tmp_path, "SECRET.txt", "ticket-#\\d+\n")
    assert load_banlist(str(tmp_path)) == {"SECRET": ["ticket-#\\d+"]}


def test_invalid_regex_names_file_and_line(tmp_path):
    write(tmp_path, "PERSON.txt", "fine\n(unclosed\n")
    with pytest.raises(ValueError, match=r"PERSON\.txt:2: invalid regex"):
        load_banlist(str(tmp_path))


def test_regex_matching_empty_string_is_rejected(tmp_path):
    write(tmp_path, "PERSON.txt", "a*\n")
    with pytest.raises(ValueError, match="empty string"):
        load_banlist(str(tmp_path))


@pytest.mark.parametrize("name", ["bad-name.txt", "1abc.txt", "x" * 33 + ".txt"])
def test_bad_type_names_are_rejected(tmp_path, name):
    write(tmp_path, name, "foo\n")
    with pytest.raises(ValueError, match="file name"):
        load_banlist(str(tmp_path))


def test_same_type_in_two_spellings_is_merged(tmp_path):
    write(tmp_path, "person.txt", "a1\n")
    write(tmp_path, "PERSON.txt", "b2\n")
    assert load_banlist(str(tmp_path)) == {"PERSON": ["b2", "a1"]}


def test_bundled_examples_load_and_match():
    import regex

    from piihole.banlist import FLAGS

    banned = load_banlist(str(Path(__file__).parent.parent / "examples" / "banlist"))
    assert {"SECRET", "PRIVATE_KEY"} <= banned.keys()

    def hits(entity_type, text):
        return any(regex.search(p, text, FLAGS) for p in banned[entity_type])

    assert hits("SECRET", "token xoxb-1234567890-1234567890123-AbCdEfGhIjKlMnOpQrStUvWx")
    assert hits("SECRET", "key=glpat-abcdefghij0123456789")
    assert hits("PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\n" + "A" * 80 + "\n-----END PRIVATE KEY-----")
    assert not hits("SECRET", "an ordinary sentence about version 1.2.3")
