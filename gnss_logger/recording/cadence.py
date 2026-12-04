"""Bounded receiver-epoch observations, independent of delivery and configuration."""
from collections import deque
import math
from statistics import median_low


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('Expected a finite number')
    try:
        value = float(value)
    except (OverflowError, ValueError):
        raise ValueError('Expected a finite number') from None
    if not math.isfinite(value):
        raise ValueError('Expected a finite number')
    return value


def validate_rate(value):
    """Return a usable positive Hz value; booleans are not rates."""
    value = _finite(value)
    if value <= 0 or not math.isfinite(1.0 / value):
        raise ValueError('Expected rate must be finite and positive')
    return value


class Cadence:
    def __init__(self, expected_hz):
        self.expected_hz = validate_rate(expected_hz)
        self.samples = deque(maxlen=31)
        self.previous = None

    def update(self, gps_s, reset=False):
        gps_s = _finite(gps_s)
        if reset:
            self.samples.clear()
            self.previous = None
        if self.previous is not None:
            delta = gps_s - self.previous
            if math.isfinite(delta) and delta > 0 and math.isfinite(1.0 / delta):
                self.samples.append(delta)
            else:
                self.samples.clear()
        self.previous = gps_s
        return self.snapshot()

    def snapshot(self):
        period = median_low(self.samples) if self.samples else None
        hz = 1.0 / period if period is not None else None
        confident = (len(self.samples) >= 3 and
                     sum(abs(sample / period - 1) <= 0.1 for sample in self.samples)
                     >= max(3, math.ceil(len(self.samples) * 0.75)))
        return dict(expected_hz=self.expected_hz, observed_hz=hz,
                    period_s=period, sample_count=len(self.samples),
                    confidence='HIGH' if confident else ('LOW' if period else 'NONE'),
                    status='STABLE' if confident else ('OBSERVING' if period else 'UNKNOWN'),
                    rate_mismatch=bool(confident and abs(hz / self.expected_hz - 1) > 0.1),
                    gap_limit_s=max(5.0, min(float.fromhex('0x1.fffffffffffffp+1023'),
                                           3 * period)) if confident else 60.0)
