import pytest

from ratelimiter import Rate, parse_rate


@pytest.mark.parametrize(
    "spec, expected",
    [
        ("100/minute", Rate(100, 60_000)),
        ("10/second", Rate(10, 1_000)),
        ("5/10s", Rate(5, 10_000)),
        ("1000 / hour", Rate(1000, 3_600_000)),
        ("3/2days", Rate(3, 172_800_000)),
    ],
)
def test_parse_valid(spec, expected):
    assert parse_rate(spec) == expected


@pytest.mark.parametrize("spec", ["", "abc", "10", "10/fortnight", "0/minute", "-1/minute", "10/0s"])
def test_parse_invalid(spec):
    with pytest.raises(ValueError):
        parse_rate(spec)


def test_token_rate_per_ms():
    assert parse_rate("10/second").per_ms == pytest.approx(0.01)
