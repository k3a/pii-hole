from __future__ import annotations

# At most a fifth of the value is ever shown, split between a prefix and a
# suffix. The prefix mostly identifies the kind of value (`sk-ab`, `ghp_x`); the
# suffix lets you recognise your own secret when the prefix is not enough.
# The suffix is capped lower than the prefix since the tail of a key is random
# and therefore more useful to an attacker per character than a vendor prefix.
MAX_PREFIX = 5
MAX_SUFFIX = 2
VISIBLE_FRACTION = 5  # show at most 1/5 of the value

# A fixed-length mask, so the stored form does not reveal the value's length.
MASK = "***"


def mask_value(value: str) -> str:
    budget = len(value) // VISIBLE_FRACTION
    suffix = min(MAX_SUFFIX, budget // 2)
    prefix = min(MAX_PREFIX, budget - suffix)
    return value[:prefix] + MASK + (value[len(value) - suffix :] if suffix else "")
