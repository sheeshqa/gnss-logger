"""Offline GUI cadence and explicit bounded resume controls."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

HAS_QT = importlib.util.find_spec('PySide6') is not None
if HAS_QT:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from gnss_logger.gui.pages.recording import RecordingPage
    from gnss_logger.gui.receiver_coordinator import ReceiverCoordinator


@unittest.skipUnless(HAS_QT, 'Optional GUI extra is not installed')
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.page = RecordingPage(mock=True, operational=True)
        self.coordinator = ReceiverCoordinator(SimpleNamespace(is_mock=True))
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.coordinator.deleteLater)
        self.addCleanup(self.coordinator._housekeeping.stop)

    def ready(self, handle):
        c = self.coordinator
        c._handle = handle
        c._auto_enabled = c._auto_capable = True
        c._auto_snapshot = dict(ledger_path='attempt/auto-ledger.jsonl', ledger_counts={'deferred': 40})
        return c

    def test_request_is_explicit_and_old_handles_are_safe(self):
        handle = SimpleNamespace(request_auto_resume=Mock(return_value=True),
                                 set_auto_conversion=Mock())
        c = self.ready(handle)
        c.set_auto_conversion(False)
        c.set_auto_conversion(True)
        handle.request_auto_resume.assert_not_called()
        self.assertTrue(c.request_auto_resume())
        handle.request_auto_resume.assert_called_once_with()
        self.page.apply_state(c.view())
        self.assertTrue(self.page.resume_auto.isEnabled())
        text = self.page.auto_resume_status.text()
        for value in ('40', '32', 'auto-ledger.jsonl', 'completion not confirmed'):
            self.assertIn(value, text)
        c._handle = SimpleNamespace()
        self.assertFalse(c.request_auto_resume())
        self.assertFalse(c.view()['can_resume_auto'])

    def test_resume_requires_active_enabled_ready_ledger(self):
        c = self.ready(SimpleNamespace(request_auto_resume=Mock(return_value=True)))
        for attr, value in (('_auto_enabled', False), ('_auto_capable', False),
                            ('_auto_snapshot', None), ('closing', True),
                            ('_stop_requested', True), ('_record_complete', True),
                            ('_terminal_received', True), ('_handle', None)):
            previous = getattr(c, attr)
            setattr(c, attr, value)
            self.assertFalse(c.request_auto_resume())
            self.page.apply_state(c.view())
            self.assertFalse(self.page.resume_auto.isEnabled())
            setattr(c, attr, previous)

    def test_observed_rate_and_warning_visible_without_config_change(self):
        self.page.expected_hz.setValue(7)
        self.page.render_snapshot({'extensions': {'gnss_logger.diagnostics': {'timing': {
            'observed_rate': {'observed_hz': 1.0, 'confidence': 'HIGH'},
            'rate_mismatch_warning': 'Observed rate mismatch',
            'gap_basis': 'expected_hz_not_loss_proof'}}}})
        for value in ('1.0', 'HIGH', 'Observed rate mismatch', 'expected_hz_not_loss_proof'):
            self.assertIn(value, self.page.quality.text())
        self.assertEqual(self.page.expected_hz.value(), 7)
        self.page.render_identity({'report': {'timing': {
            'observed_rate': {'observed_hz': 1.0},
            'rate_mismatch_warning': 'Observed rate mismatch'}}})
        self.assertIn('1.0', self.page.identity.text())
        self.assertIn('Observed rate mismatch', self.page.identity.text())

    def test_admission_failure_disables_resume_and_remains_visible_after_request(self):
        handle = SimpleNamespace(request_auto_resume=Mock(return_value=True))
        c = self.ready(handle)
        self.assertTrue(c.request_auto_resume())
        c._auto_snapshot.update(enabled=False, statuses={'ADMISSION_FAILED': 1},
                                last_error='ledger admission failed')
        self.assertFalse(c.request_auto_resume())
        handle.request_auto_resume.assert_called_once_with()
        self.page.apply_state(c.view())
        self.assertFalse(self.page.resume_auto.isEnabled())
        text = self.page.auto_resume_status.text()
        for value in ('"worker_enabled": false', '"admission_failed": 1', 'ledger admission failed'):
            self.assertIn(value, text)
        c._auto_snapshot.update(enabled=True, closed=True)
        self.assertFalse(c.request_auto_resume())
