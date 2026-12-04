from __future__ import annotations

# Only a prefix is ever kept, never a suffix: the tail of a key or password is
# as sensitive as its head, while a short prefix mostly identifies the kind of
# value (`sk-ab`, `ghp_x`, `jean`). A fifth of the value, capped, means short
# values are almost entirely hidden and long ones never expose more than 5 chars.
MAX_VISIBLE = 5

# A fixed-length mask, so the stored form does not reveal the value's length.
MASK = "***"


def mask_value(value: str) -> str:
    return value[: min(MAX_VISIBLE, len(value) // 5)] + MASK
