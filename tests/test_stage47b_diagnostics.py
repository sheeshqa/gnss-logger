"""Observed cadence remains separate from legacy scientific counters."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

from gnss_logger.diagnostics import Diagnostics
from gnss_logger.mock import synthetic_epoch
from gnss_logger.phase import PhaseTracker
from gnss_logger.device.ubx import UBXParser, rawx
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings


class DiagnosticsTests(unittest.TestCase):
    def test_observed_rate_independent_of_expected_preserves_phase_and_gaps(self):
        start = datetime(2026, 10, 29, tzinfo=timezone.utc)
        for expected in (0.001, 1, 7, 1000):
            diag, phase = Diagnostics(expected), PhaseTracker(expected)
            for second in range(7):
                frame = synthetic_epoch(start + timedelta(seconds=second))
                diag.feed(frame)
                phase.update(rawx(UBXParser().feed(frame)[0][2]))
            report = diag.report()
            timing = report['timing']
            self.assertEqual(timing['observed_rate']['observed_hz'], 1)
            self.assertEqual(timing['observed_rate']['rate_mismatch'], expected != 1)
            self.assertEqual(bool(timing['rate_mismatch_warning']), expected != 1)
            self.assertEqual(timing['gap_basis'], 'expected_hz_not_loss_proof')
            self.assertEqual(timing['gap_events'], 6 if expected > 1.5 else 0)
            self.assertEqual(timing['estimated_missing_epochs'], 6 * (expected - 1) if expected > 1.5 else 0)
            self.assertEqual(report['phase_quality'], phase.report())
            self.assertEqual(diag.expected_hz, expected)

    def test_settings_and_diagnostics_reject_invalid_rates_cleanly(self):
        binding = DeviceBinding('ZED-F9P', 1, 2, usb_serial='test')
        for value in (True, False, float('nan'), float('inf'), -float('inf'),
                      0, -1, 10**10000, '1'):
            for factory in (lambda: Diagnostics(value), lambda: RecordSettings(
                    Path('output'), 'MOCK', binding, 1, expected_hz=value)):
                with self.assertRaises(ValueError):
                    factory()

    def test_empty_observation_does_not_claim_a_rate(self):
        timing = Diagnostics().report()['timing']
        self.assertIsNone(timing['observed_rate']['observed_hz'])
        self.assertIsNone(timing['rate_mismatch_warning'])
