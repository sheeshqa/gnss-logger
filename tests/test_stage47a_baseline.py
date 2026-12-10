"""Historical Stage47a probes, with corrected Stage47b time regression expectations.

The saved Stage47a evidence describes the old failures; these time assertions
exercise the repaired contract. Other probes remain historical characterization.
"""
import json
from pathlib import Path
import tempfile
import unittest

from stage47a_synthetic import probe_time, probe_projection, probe_auto, probe_missing_nav, probe_child, probe_gui_guard


class Stage47aBaselineTests(unittest.TestCase):
    def test_time_characterization(self):
        result = probe_time()
        self.assertEqual(result['control'][-1]['snapshot']['generation'], 0)
        # Historical Stage47a rejected this delivery delay as a discontinuity.
        self.assertEqual(result['delayed'][-1]['snapshot']['generation'], 0)
        self.assertEqual(result['delayed'][-1]['snapshot']['state'], 'VALID')
        self.assertEqual(result['stale_sfrbx']['snapshot']['reason'], 'delivery_stale')
        self.assertEqual(result['stale_sfrbx']['snapshot']['generation'], 0)
        self.assertTrue(result['stale_sfrbx']['decision']['hold'])
        self.assertIsNone(result['stale_sfrbx']['decision']['day'])
        for name, reason in [('reset', 'invalid_rawx_time'), ('invalid_week', 'invalid_rawx_time'), ('leap', 'leap_ambiguity')]:
            self.assertEqual(result[name][-1]['snapshot']['reason'], reason)
        self.assertEqual(result['gps_week'][-1]['snapshot']['generation'], 0)
        self.assertEqual(result['midnight'][-1]['snapshot']['generation'], 0)
        self.assertEqual(result['midnight'][-1]['decision']['day'], '2026-10-29')
        json.dumps(result)

    def test_actual_projection_characterization(self):
        with tempfile.TemporaryDirectory() as root:
            result = probe_projection(Path(root))
            self.assertEqual(result['1']['segments'], 1)
            # Historical Stage47a produced 72 fragments solely from expected Hz.
            self.assertEqual(result['0.001']['segments'], 1)
            for value in result.values():
                self.assertEqual(value['generation'], 0)
                self.assertEqual(value['rawx_epochs'], 72)
                self.assertTrue(value['primary_exact'])
                self.assertEqual(value['unarchived'], 0)
            json.dumps(result)

    def test_bounded_auto_characterization(self):
        with tempfile.TemporaryDirectory() as root:
            result = probe_auto(Path(root))
        self.assertEqual((result['full']['active'], result['full']['queued'], result['full']['deferred']), (True, 32, 1))
        self.assertFalse(result['overflow_return'])
        self.assertFalse(result['off_return'])
        self.assertFalse(result['off_cancelled'])
        self.assertTrue(result['token_cancelled'])
        self.assertEqual(result['after_cancel']['queued'], 32)
        self.assertEqual(result['processed_ids'], result['accepted_ids'])
        self.assertEqual(result['durable_deferred_ids'], [])
        self.assertEqual(result['summary']['deferred'], 1)
        self.assertFalse(result['thread_alive'])

    def test_missing_nav_characterization(self):
        with tempfile.TemporaryDirectory() as root:
            result = probe_missing_nav(Path(root))
            self.assertEqual(result['strict']['status'], 'INCOMPLETE_NAVIGATION')
            self.assertEqual(result['strict']['outputs'], {})
            self.assertEqual(result['opt_in']['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION')
            self.assertEqual(set(result['opt_in']['outputs']), {'obs'})
            self.assertTrue(all(Path(p).is_file() for p in result['opt_in']['outputs'].values()))

    def test_direct_child_cancellation_characterization(self):
        with tempfile.TemporaryDirectory() as root:
            result = probe_child(Path(root))
        self.assertTrue(result['outcome'].get('interrupted'))
        self.assertTrue(result['reaped'])
        self.assertFalse(result['thread_alive'])
        self.assertIsNone(result['poll_before_cancel'])
        self.assertGreater(result['executable_fingerprint']['bytes'], 0)
        self.assertGreaterEqual(result['cancel_to_invoke_finish_s'], 0)
        self.assertEqual([item['event'] for item in result['trace']],
                         ['spawn', 'ready', 'cancel_request', 'invoke_interrupted', 'reaped'])
        json.dumps(result)

    def test_closed_neighbor_gui_guard_characterization(self):
        with tempfile.TemporaryDirectory() as root:
            result = probe_gui_guard(Path(root))
        if not result['available']:
            self.fail('Optional GUI guard baseline requires PySide6: '+result['reason'])
        # Stage47e moves admission to the shared worker; the GUI must no longer
        # blanket-block a proven closed neighbor. Actual admission is covered
        # by Stage47e GUI/integration regressions, not this inert probe.
        self.assertFalse(result['blocked'])
        self.assertEqual(result['start_calls'], 1)
        self.assertEqual(result['artifact_state'], 'CLOSED_COMPLETE')
        self.assertTrue(result['fingerprint_verified'])
        self.assertNotEqual(result['archive_run_id'], result['active_run_id'])
