"""Conservative receiver time policy, independent of the host UTC calendar."""
from ..device.ubx import rawx
from ..timebase import rawx_utc
from .cadence import Cadence, validate_rate


class TimeResolver:
    def __init__(self, expected_hz=1):
        expected_hz = validate_rate(expected_hz)
        self.cadence = Cadence(expected_hz)
        self.period = 1.0 / expected_hz
        self.ttl = 5.0
        self.tolerance = 2.0
        self.stale = False
        self.state, self.generation = 'UNDATED', 0
        self.anchor = self.candidate = None
        self.reason = 'no_anchor'
        self.delivery_stale_events = 0
        self.last_arrival_gap_s = None
        self.max_arrival_gap_s = 0.0
        self.last_arrival_stale = False
        self._delivery_episode_stale = False

    def _drop(self, reason, reset_cadence=True):
        self.generation += 1
        self.state, self.reason = 'DISCONTINUITY', reason
        self.anchor = self.candidate = None
        self.stale = False
        if reset_cadence:
            self.cadence = Cadence(self.cadence.expected_hz)

    def _consistent(self, before, after):
        delta = after['gps'] - before['gps']
        return (before['leap'] == after['leap']
                and 0 < delta <= self.cadence.snapshot()['gap_limit_s'])

    def update(self, frame, monotonic_ns):
        """Return routing and a decision for any prior pending candidate range."""
        result = dict(day=None, hold=False, release=False, release_day=None)
        before = self.candidate or self.anchor
        self.last_arrival_gap_s = ((monotonic_ns - before['ns']) / 1e9
                                   if before else None)
        self.last_arrival_stale = (self.last_arrival_gap_s is not None
                                   and self.last_arrival_gap_s > self.ttl)
        if self.last_arrival_gap_s is not None:
            self.max_arrival_gap_s = max(self.max_arrival_gap_s, self.last_arrival_gap_s)
        if self.last_arrival_stale and not self._delivery_episode_stale:
            # Saturating scalar count: no history grows with capture duration.
            self.delivery_stale_events = min(self.delivery_stale_events + 1, 2**63 - 1)
            self._delivery_episode_stale = True
        # A RAWX arrival ends the delivery episode even if its GNSS time is invalid.
        if frame[:2] == (2, 0x15):
            self._delivery_episode_stale = False
        if before and monotonic_ns < before['ns']:
            result['release'] = self.candidate is not None or self.stale
            self._drop('arrival_gap_or_clock_jump')
        if frame[:2] != (2, 0x15):
            if before and (monotonic_ns-before['ns'])/1e9 > self.ttl:
                self.stale = True
                self.reason = 'delivery_stale'
            result['hold'] = self.candidate is not None or self.stale
            result['day'] = self.anchor['day'] if self.anchor and not self.stale else None
            return result
        try:
            epoch = rawx(frame[2])
            if (not epoch['leap_seconds_valid'] or epoch['clock_reset']
                    or not 1024 <= epoch['week'] <= 8191
                    or not -64 <= epoch['leap_seconds'] <= 64):
                raise ValueError('Invalid or ambiguous RAWX time flags/range')
            stamp = rawx_utc(epoch)
            current = dict(gps=epoch['week']*604800+epoch['tow_s'],
                leap=epoch['leap_seconds'], utc=stamp.isoformat(), day=stamp.date().isoformat(), ns=monotonic_ns)
        except (ValueError, OverflowError):
            result['release'] |= self.candidate is not None or self.stale
            self._drop('invalid_rawx_time')
            return result
        previous = self.candidate or self.anchor
        consistent = previous is None or self._consistent(previous, current)
        # Observe after evaluating the prior limit: a jump cannot authorize itself.
        self.cadence.update(current['gps'])
        if previous and not consistent:
            result['release'] |= self.candidate is not None or self.stale
            leap_changed = previous['leap'] != current['leap']
            self._drop('leap_ambiguity' if leap_changed else 'gnss_discontinuity',
                       reset_cadence=leap_changed or current['gps'] <= previous['gps'])
            if leap_changed:
                return result  # Do not date the transition frame itself.
        was_stale = self.stale
        if self.stale and self.anchor:
            result.update(release=True, release_day=(self.anchor['day']
                          if self.anchor['day'] == current['day'] else None))
        self.stale = False
        if self.candidate:
            result.update(release=True, release_day=(self.candidate['day']
                          if not was_stale or self.candidate['day'] == current['day'] else None),
                          day=current['day'])
            self.state, self.reason = 'VALID', 'two_consistent_rawx'
            self.anchor, self.candidate = current, None
        elif self.anchor and self.anchor['day'] == current['day']:
            self.anchor = current
            self.state, self.reason = 'VALID', 'continuous_rawx'
            result['day'] = current['day']
        else:
            self.state, self.reason = 'CANDIDATE', 'new_anchor_or_day'
            self.candidate, self.anchor = current, None
            result['hold'] = True
        return result

    def snapshot(self):
        return dict(state=self.state, generation=self.generation, reason=self.reason,
                    anchor=self.anchor, candidate=self.candidate, delivery_stale=self.stale,
                    delivery=dict(stale_events=self.delivery_stale_events,
                                  last_arrival_gap_s=self.last_arrival_gap_s,
                                  max_arrival_gap_s=self.max_arrival_gap_s,
                                  last_arrival_stale=self.last_arrival_stale),
                    cadence=self.cadence.snapshot())

    def binding(self):
        anchor = self.anchor if not self.stale else None
        return dict(status='VALID' if anchor else ('DISCONTINUITY' if self.state == 'DISCONTINUITY' else 'UNDATED'),
            receiver_utc=anchor['utc'] if anchor else None,
            source='RAWX' if anchor else 'NONE', leap_seconds_valid=anchor is not None,
            generation=self.generation)

    def policy(self):
        """Versioned rules plus legacy schema fields.

        period_s is the expected-rate hint; tolerance_s is retained solely for
        older readers. Neither participates in receiver continuity in v2.
        """
        return dict(period_s=self.period, ttl_s=self.ttl, tolerance_s=self.tolerance, anchors=2,
                    version='receiver-time/v2',
                    receiver_continuity=dict(basis='RAWX_GNSS',
                        expected_hz_affects_continuity=False, arrival_lag_affects_continuity=False,
                        bootstrap_gap_limit_s=60.0, observed_gap_multiplier=3.0,
                        minimum_gap_limit_s=5.0, sample_window=31, minimum_samples=3,
                        gap_limit_basis='prior_observed_cadence'),
                    delivery=dict(stale_threshold_s=self.ttl,
                        stale_threshold_basis='fixed_since_last_rawx',
                        stale_action='hold_until_confirmed_rawx_or_undated'))
