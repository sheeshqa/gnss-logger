"""S46-01 receiver continuity and bounded stale projection; no hardware."""
from datetime import timedelta
import json
import struct
import unittest

from test_stage2_record import identity
from test_stage23_time import START, raw
import test_stage23_projection as projection_helpers
from gnss_logger.mock import synthetic_epoch, synthetic_nav
from gnss_logger.recording.cadence import Cadence, validate_rate
from gnss_logger.recording.time_policy import TimeResolver


class TimePolicyTests(unittest.TestCase):
    def epoch(self, resolver, second, arrival=None, **options):
        return resolver.update(raw(START + timedelta(seconds=second), **options),
                               int((second if arrival is None else arrival) * 1e9))

    def test_delivery_lag_batching_and_expected_rate_do_not_drop(self):
        for expected in (0.001, 1, 7, 1000):
            t = TimeResolver(expected)
            for second, arrival in ((0, 0), (1, 1), (2, 20), (3.021, 20), (4.021, 20)):
                self.epoch(t, second, arrival)
            self.assertEqual(t.generation, 0)
            self.assertEqual(t.state, 'VALID')
            self.assertEqual(t.cadence.snapshot()['rate_mismatch'], expected != 1)

    def test_direct_delayed_rawx_observable_without_generation_change(self):
        t = TimeResolver()
        self.epoch(t, 3, 0); self.epoch(t, 4, 1)
        self.epoch(t, 5, 20)
        snapshot = t.snapshot()
        self.assertEqual(snapshot['delivery'], dict(stale_events=1,
            last_arrival_gap_s=19.0, max_arrival_gap_s=19.0, last_arrival_stale=True))
        self.assertFalse(snapshot['delivery_stale'])
        self.assertEqual(t.binding()['status'], 'VALID')
        self.assertEqual(t.generation, 0)
        self.epoch(t, 6, 20)
        delivery = t.snapshot()['delivery']
        self.assertFalse(delivery['last_arrival_stale'])
        self.assertEqual(delivery['stale_events'], 1)
        self.assertEqual(delivery['max_arrival_gap_s'], 19)
        policy = t.policy()
        self.assertEqual(policy['version'], 'receiver-time/v2')
        self.assertFalse(policy['receiver_continuity']['expected_hz_affects_continuity'])
        self.assertEqual(policy['delivery']['stale_threshold_s'], 5)
        json.dumps(snapshot, allow_nan=False)

    def test_stale_delivery_episode_count_is_not_per_held_frame(self):
        t = TimeResolver()
        self.epoch(t, 3, 0); self.epoch(t, 4, 1)
        for arrival in (10, 11, 12):
            t.update((2, 0x13, b''), arrival * 10**9)
        self.epoch(t, 5, 13)
        self.assertEqual(t.snapshot()['delivery']['stale_events'], 1)
        self.epoch(t, 6, 30)
        self.assertEqual(t.snapshot()['delivery']['stale_events'], 2)
        self.assertEqual(t.generation, 0)

    def test_stale_bridge_requires_rawx_and_no_new_generation(self):
        t = TimeResolver()
        self.epoch(t, 3, 0); self.epoch(t, 4, 1)
        anchor = t.anchor
        for arrival in (7, 10, 100):
            decision = t.update((2, 0x13, b''), arrival * 10**9)
            self.assertTrue(decision['hold'])
            self.assertIsNone(decision['day'])
            self.assertIsNone(t.binding()['receiver_utc'])
        decision = self.epoch(t, 5, 101)
        self.assertEqual(decision['release_day'], '2026-10-29')
        self.assertEqual(t.generation, 0)
        self.assertEqual(anchor['utc'], (START + timedelta(seconds=4)).isoformat())
        self.assertEqual(t.binding()['status'], 'VALID')

    def test_stale_midnight_bridge_falls_back_undated(self):
        t = TimeResolver()
        self.epoch(t, 0); self.epoch(t, 1)
        t.update((2, 0x13, b''), 10 * 10**9)
        decision = self.epoch(t, 2, 11)
        self.assertTrue(decision['release'])
        self.assertIsNone(decision['release_day'])
        self.assertTrue(decision['hold'])
        self.assertEqual(self.epoch(t, 3, 12)['day'], '2026-10-29')
        self.assertEqual(t.generation, 0)

    def test_stale_candidate_crossing_midnight_is_undated(self):
        t = TimeResolver()
        self.epoch(t, 1)
        t.update((2, 0x13, b''), 10 * 10**9)
        decision = self.epoch(t, 2, 11)
        self.assertTrue(decision['release'])
        self.assertIsNone(decision['release_day'])
        self.assertEqual(decision['day'], '2026-10-29')

    def test_actual_slow_rates_independent_of_expected(self):
        for period in (30, 1000):
            t = TimeResolver(7)
            for index in range(7):
                self.epoch(t, period * index)
            self.assertEqual(t.state, 'VALID')
            self.assertAlmostEqual(t.cadence.snapshot()['observed_hz'], 1 / period)
            if period == 30:
                self.assertEqual(t.generation, 0)

    def test_isolated_forward_jump_cannot_enlarge_own_limit(self):
        for trained in (False, True):
            t = TimeResolver()
            for second in range(5 if trained else 2):
                self.epoch(t, second)
            decision = self.epoch(t, 1000)
            self.assertEqual(t.generation, 1)
            self.assertIsNone(decision['day'])
            self.assertLess(t.cadence.snapshot()['gap_limit_s'], 1000)

    def test_reset_leap_backward_week_and_clock_jump_stay_conservative(self):
        for options in ({'flags': 3}, {'flags': 0}, {'leap': 19}, {'leap': 17}):
            t = TimeResolver(); self.epoch(t, 0); self.epoch(t, 1)
            self.assertIsNone(self.epoch(t, 2, **options)['day'])
            self.assertEqual(t.generation, 1)
        for second, arrival in ((0, 2), (2, 0)):
            t = TimeResolver(); self.epoch(t, 0); self.epoch(t, 1)
            self.assertIsNone(self.epoch(t, second, arrival)['day'])
            self.assertEqual(t.generation, 1)
        body = bytearray(raw()[2]); struct.pack_into('<H', body, 8, 0)
        t = TimeResolver(); self.epoch(t, 0); self.epoch(t, 1)
        self.assertIsNone(t.update((2, 0x15, bytes(body)), 2 * 10**9)['day'])
        self.assertEqual(t.reason, 'invalid_rawx_time')

    def test_cadence_validation_and_bound(self):
        for value in (True, False, float('nan'), float('inf'), -1, 0, 10**10000, '1'):
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError):
                    validate_rate(value)
        c = Cadence(1)
        for value in (True, float('nan'), 10**10000):
            with self.assertRaises(ValueError):
                c.update(value)
        for second in range(1000):
            c.update(second)
        self.assertEqual(c.snapshot()['sample_count'], 31)
        self.assertEqual(c.snapshot()['observed_hz'], 1)
        self.assertFalse(c.snapshot()['rate_mismatch'])
        c.update(1000, reset=True)
        self.assertEqual(c.snapshot()['confidence'], 'NONE')
        json.dumps(c.snapshot(), allow_nan=False)


class ProjectionTimeTests(unittest.TestCase):
    # Reuse helpers without collecting or running any pre-existing test cases.
    run_record = projection_helpers.ProjectionTests.run_record
    verify_projection = projection_helpers.ProjectionTests.verify_projection

    def test_stale_hold_release_and_final_undated_provenance(self):
        steps = [(0, synthetic_epoch(START + timedelta(seconds=3))),
                 (1, synthetic_epoch(START + timedelta(seconds=4))),
                 (10, synthetic_nav() + b'noise'),
                 (11, synthetic_epoch(START + timedelta(seconds=5))),
                 (20, synthetic_nav())]
        c, report, manifest, events, original = self.run_record(
            [(0, identity())] + steps)
        artifacts = self.verify_projection(c, original)
        self.assertEqual(report['projection']['generation'], 0)
        self.assertEqual(sum(a['kind'] == 'DAILY' for a in artifacts), 1)
        self.assertTrue(any(a['kind'] == 'UNDATED' and a['source_end'] == len(original)
                            for a in artifacts))
        self.assertFalse(report['projection']['failed'])
        self.assertTrue(report['projection']['finished'])
        # Controller's independent stale-at-stop check remains conservative.
        self.assertEqual(manifest['exit_code'], 1)


if __name__ == '__main__':
    unittest.main()
