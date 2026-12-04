"""Explicit Auto reset policy API and CLI, no receiver or native converter."""
from pathlib import Path
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from gnss_logger.cli import main, parser
from gnss_logger.application.auto_resume import resume_auto
from gnss_logger.application.recording import RecordingHandle, run_recording
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings


class AutoPolicyApplicationTests(unittest.TestCase):
    def test_resume_incomplete_exit_and_explicit_forwarding(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                result = {'conversion': {'statuses': {
                    'OBS_ONLY_INCOMPLETE_NAVIGATION': 1, 'SUCCESS': 1},
                    'ledger_counts': {'completed': 2}}}
                output = io.StringIO()
                with patch('gnss_logger.application.auto_resume.resume_auto',
                           return_value=result) as resume, \
                        patch('serial.Serial', side_effect=AssertionError('COM forbidden')), \
                        patch('subprocess.Popen', side_effect=AssertionError('native forbidden')), \
                        contextlib.redirect_stdout(output):
                    code = main(['auto-resume', '--attempt', 'completed-attempt'] +
                        (['--auto-reset-obs-without-nav'] if enabled else []))
                self.assertEqual(code, 3)
                self.assertEqual(json.loads(output.getvalue())['exit_code'], 3)
                kwargs = dict(config=None, limit=32)
                if enabled:
                    kwargs['auto_reset_obs_without_nav'] = True
                resume.assert_called_once_with(Path('completed-attempt'), **kwargs)

    def test_resume_cli_policy_is_explicit_and_default_off(self):
        plain = parser().parse_args(['auto-resume', '--attempt', 'attempt'])
        enabled = parser().parse_args(['auto-resume', '--attempt', 'attempt',
                                      '--auto-reset-obs-without-nav'])
        self.assertFalse(plain.auto_reset_obs_without_nav)
        self.assertTrue(enabled.auto_reset_obs_without_nav)

    def test_record_cli_has_independent_auto_policy_switch(self):
        args = ['record', '--output', 'runs', '--port', 'COM_TEST', '--model',
                'ZED-F9P', '--vid', '1', '--pid', '2', '--usb-location', 'test', '--seconds', '1']
        self.assertFalse(parser().parse_args(args).auto_reset_obs_without_nav)
        self.assertTrue(parser().parse_args(args + ['--auto-reset-obs-without-nav']).auto_reset_obs_without_nav)

    def settings(self, root):
        return RecordSettings(root / 'runs', 'COM_TEST',
            DeviceBinding('ZED-F9P', 1, 2, usb_location='test'), 1,
            daily_root=root / 'data')

    def test_invalid_policy_rejected_before_io(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = self.settings(Path(temporary))
            for value in (1, None, 'true'):
                with self.subTest(value=value):
                    with self.assertRaises(ValueError):
                        RecordingHandle(settings, auto_reset_obs_without_nav=value)
                    with self.assertRaises(ValueError):
                        run_recording(settings, auto_reset_obs_without_nav=value)
                    with self.assertRaises(ValueError):
                        resume_auto(Path('does-not-exist'), auto_reset_obs_without_nav=value)
            self.assertFalse(settings.output.exists())

    def test_enabled_policy_requires_auto_configuration(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = self.settings(Path(temporary))
            with self.assertRaises(ValueError):
                RecordingHandle(settings, auto_reset_obs_without_nav=True)
            with self.assertRaises(ValueError):
                run_recording(settings, auto_reset_obs_without_nav=True)
            self.assertFalse(settings.output.exists())
