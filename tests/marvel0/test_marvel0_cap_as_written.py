"""INV-15: a per-step cap the client is given never allows more than the site does.

The client reads each limit from the command text. ``site.number`` writes ten
significant digits, so two things have to hold:

* the site's ``[safety]`` numbers survive that text unchanged (``too_precise``
  otherwise), so the 10 Hz command carries exactly the site's value;
* above 10 Hz, ``scaled_cap`` divides that text exactly and rounds down, so
  ``Decimal(text) * hz <= Decimal(10 Hz text) * 10``.

Proof of the second, for any finite positive ``v`` and rate ``hz > 10``: let
``t = number(v)`` and ``q = Decimal(t) * 10 / hz``. Both roundings in
``scaled_cap`` go toward zero, so its ``d <= q``; ``d`` has at most ten
significant digits, so ``number(float(d))`` writes ``d`` back exactly (checked
below as ``Decimal(text) == d``); hence ``Decimal(text) * hz <= Decimal(t) * 10``.
The tests check every step on every value with at most four significant digits
in the site's ranges and on a seeded sample of ten-digit ones. Before 2026-12-12
the float quotient was rounded to the nearest ten digits: at 20, 25 and 50 Hz it
went over the 10 Hz text for 30335, 44678 and 22487 of 144680 random ten-digit
caps the site accepts.
"""

import functools
import random
from decimal import Decimal

import pytest
from test_marvel0_site import invalid

from levi.marvel0 import command as C
from levi.marvel0 import site as S

FAST = [hz for hz in C.CONTROL_HZ_OPTIONS if hz > C.REFERENCE_HZ]


@functools.cache
def short_values(top):
    """Every value in (0, top] with at most four significant digits, down to 1e-6."""
    out = set()
    for exponent in range(-9, 0):
        for mantissa in range(1, 10000):
            value = float(Decimal(mantissa).scaleb(exponent))
            if 1e-6 <= value <= top:
                out.add(value)
    return tuple(sorted(out))


def allowed(text, hz):
    return Decimal(text) * max(hz, C.REFERENCE_HZ)


def ceiling(value):
    return Decimal(S.number(value)) * C.REFERENCE_HZ


def check(value, hz):
    text = C.scaled_cap(value, hz)
    assert allowed(text, hz) <= ceiling(value), (value, hz, text)
    # Tight: rounding down loses less than one unit in the tenth digit.
    assert allowed(text, hz) > ceiling(value) * (1 - Decimal("1e-9")), (value, hz)
    return text


@pytest.mark.parametrize("hz", C.CONTROL_HZ_OPTIONS)
def test_every_short_cap_allows_at_most_the_10_hz_speed_and_is_written_as_before(hz):
    """Equivalence on the values a person writes: the text is the one the
    rounding to the nearest gave, wherever that one was within the limit."""
    for value in short_values(0.5):
        text = check(value, hz)
        before = S.number(value * C.REFERENCE_HZ / hz if hz > 10 else value)
        assert text == before or allowed(before, hz) > ceiling(value), (value, hz)


@pytest.mark.parametrize("hz", FAST)
def test_ten_digit_caps_allow_at_most_the_10_hz_speed(hz):
    rng = random.Random(15 + hz)
    for _ in range(20000):
        digits = Decimal(rng.randint(10**9, 10**10 - 1)).scaleb(rng.randint(-11, -10))
        value = float(digits)
        if 0 < value <= 0.5:
            check(value, hz)


@pytest.mark.parametrize(
    "value,hz,nearest,down",
    [
        (0.09166568761, 20, "0.04583284381", "0.0458328438"),
        (0.4280387012, 25, "0.1712154805", "0.1712154804"),
        (0.08988409533, 50, "0.01797681907", "0.01797681906"),
    ],
)
def test_the_counterexamples_are_rounded_down(value, hz, nearest, down):
    assert S.number(value * C.REFERENCE_HZ / hz) == nearest  # the old text
    assert allowed(nearest, hz) > ceiling(value)
    assert C.scaled_cap(value, hz) == down


SAFETY_NUMBERS = [
    ("min_z_floor", 0.0250000000001),
    ("min_z_default", 0.0300000000001),
    ("max_xy", 0.85000000000001),
    ("max_step_m", 0.305736999782 / 3),
    ("max_step_rad", 0.35000000000001),
    ("rx_range", [1.5, 4.0300000000001]),
    ("ry_range", [-0.6500000000001, 0.65]),
    ("rz_range", [-1.2, 1.2000000000001]),
]


@pytest.mark.parametrize("key,value", SAFETY_NUMBERS)
def test_a_safety_number_the_text_cannot_carry_is_refused(tmp_path, key, value):
    found = invalid(tmp_path, lambda d: d["safety"].update({key: value}))
    assert {"field": f"safety.{key}", "code": "too_precise"} in found


def test_every_short_safety_number_is_accepted():
    """The check refuses nothing a person writes with ten digits or fewer."""
    exact = S._as_written(S._number(0.0, 1.0, True))
    for value in short_values(1.0):
        assert exact(value) == value
    assert exact(0.1234567891) == 0.1234567891
