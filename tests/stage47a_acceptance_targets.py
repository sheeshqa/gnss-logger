"""Explicit desired contracts, intentionally outside unittest test*.py discovery.

Run explicitly after baseline characterization. These were red in Stage4.7a;
Stage4.7b checks the corrected time contract and the opt-in durable Auto path.
The legacy no-ledger worker probe remains historical characterization.
"""
from pathlib import Path
import tempfile
import unittest

from stage47a_synthetic import probe_time, probe_projection


class Stage47aAcceptanceTargets(unittest.TestCase):
    def test_delivery_delay_preserves_gnss_generation(self):
        result = probe_time()
        self.assertEqual(result['delayed'][-1]['snapshot']['generation'], 0,
                         'Continuous GNSS epochs must survive delayed delivery')

    def test_expected_rate_mismatch_does_not_fragment_projection(self):
        with tempfile.TemporaryDirectory() as root:
            result = probe_projection(Path(root))
        self.assertEqual(result['0.001']['segments'], result['1']['segments'],
                         'Wrong expected_hz alone must not create 72 segments')

    def test_deferred_artifact_has_durable_identity(self):
        # Exercise the actual durable contract, including overflow, duplicate
        # admission, Off/On and explicit recovery by a replacement worker.
        from test_stage47b_auto import AutoTests
        case = AutoTests('test_overflow_disabled_dedupe_and_new_worker_resume')
        case.debug()
