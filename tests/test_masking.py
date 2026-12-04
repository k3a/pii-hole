import pytest

from piihole.masking import MASK, mask_value


@pytest.mark.parametrize(
    ("length", "prefix", "suffix"),
    [
        (0, 0, 0),
        (4, 0, 0),
        (5, 1, 0),
        (9, 1, 0),
        (10, 1, 1),
        (15, 2, 1),
        (20, 2, 2),
        (25, 3, 2),
        (30, 4, 2),
        (35, 5, 2),
        (100, 5, 2),
        (5000, 5, 2),
    ],
)
def test_visible_split(length, prefix, suffix):
    value = "".join(chr(ord("a") + i % 26) for i in range(length))
    expected = value[:prefix] + MASK + (value[length - suffix :] if suffix else "")
    assert mask_value(value) == expected


@pytest.mark.parametrize("length", range(0, 300))
def test_never_shows_more_than_a_fifth(length):
    masked = mask_value("x" * length)
    assert (len(masked) - len(MASK)) * 5 <= length


def test_prefix_and_suffix_are_kept():
    value = "sk-" + "Zq9" * 10
    assert mask_value(value) == "sk-Z" + MASK + "q9"


def test_mask_length_does_not_reveal_value_length():
    assert len(mask_value("x" * 50)) == len(mask_value("y" * 3000))
