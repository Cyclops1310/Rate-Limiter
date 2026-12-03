"""Parse rate strings like "100/minute", "10/second", "5/10s"."""

import re
from dataclasses import dataclass

_UNITS_MS = {
    "s": 1_000, "sec": 1_000, "second": 1_000, "seconds": 1_000,
    "m": 60_000, "min": 60_000, "minute": 60_000, "minutes": 60_000,
    "h": 3_600_000, "hour": 3_600_000, "hours": 3_600_000,
    "d": 86_400_000, "day": 86_400_000, "days": 86_400_000,
}

_PATTERN = re.compile(r"^\s*(\d+)\s*/\s*(\d+)?\s*([a-z]+)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Rate:
    limit: int
    period_ms: int

    @property
    def per_ms(self) -> float:
        """Refill rate for the token bucket."""
        return self.limit / self.period_ms


def parse_rate(spec: str) -> Rate:
    match = _PATTERN.match(spec)
    if not match:
        raise ValueError(f"Invalid rate {spec!r}; expected e.g. '100/minute' or '5/10s'")
    limit, multiplier, unit = match.groups()
    unit_ms = _UNITS_MS.get(unit.lower())
    if unit_ms is None:
        raise ValueError(f"Unknown time unit {unit!r} in {spec!r}")
    limit_n = int(limit)
    period = int(multiplier or 1) * unit_ms
    if limit_n < 1 or period < 1:
        raise ValueError(f"Rate must have limit >= 1 and a positive period: {spec!r}")
    return Rate(limit=limit_n, period_ms=period)
