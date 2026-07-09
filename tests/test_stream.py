from piihole.mapping import TokenVault
from piihole.stream import StreamDetokenizer


def make_vault() -> TokenVault:
    vault = TokenVault()
    vault.tokenize("Jean Dupont", "PERSON")
    return vault


def test_token_split_across_two_chunks():
    detok = StreamDetokenizer(make_vault())
    out = detok.feed("Bonjour [PER")
    assert out == "Bonjour "
    out += detok.feed("SON_1], ça va ?")
    assert out == "Bonjour Jean Dupont, ça va ?"
    assert detok.flush() == ""


def test_token_at_start_and_end_of_stream():
    detok = StreamDetokenizer(make_vault())
    assert detok.feed("[PERSON_1] est là") == "Jean Dupont est là"
    held = detok.feed("au revoir [PERSON_1]")
    assert held + detok.flush() == "au revoir Jean Dupont"


def test_false_start_is_released():
    detok = StreamDetokenizer(make_vault())
    out = detok.feed("voir [Note") + detok.feed("] finale")
    assert out == "voir [Note] finale"


def test_unknown_complete_token_passes_through():
    detok = StreamDetokenizer(make_vault())
    assert detok.feed("x [PERSON_42] y") == "x [PERSON_42] y"


def test_flush_releases_pending_suffix():
    detok = StreamDetokenizer(make_vault())
    assert detok.feed("fin [PERS") == "fin "
    assert detok.flush() == "[PERS"


def test_oversized_bracket_run_is_released():
    detok = StreamDetokenizer(make_vault())
    text = "tableau [" + "A" * 40
    assert detok.feed(text) == text
