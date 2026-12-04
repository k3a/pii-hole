import pytest

from piihole.masking import MASK, mask_value


@pytest.mark.parametrize(
    ("length", "visible"),
    [(0, 0), (4, 0), (5, 1), (9, 1), (10, 2), (24, 4), (25, 5), (100, 5), (5000, 5)],
)
def test_visible_prefix_is_a_fifth_capped_at_five(length, visible):
    value = "".join(chr(ord("a") + i % 26) for i in range(length))
    assert mask_value(value) == value[:visible] + MASK


def test_only_the_start_is_ever_kept():
    value = "sk-" + "Zq9" * 10
    assert mask_value(value) == "sk-Zq" + MASK
    assert value[-5:] not in mask_value(value)


def test_mask_length_does_not_reveal_value_length():
    assert len(mask_value("x" * 30)) == len(mask_value("y" * 3000))
