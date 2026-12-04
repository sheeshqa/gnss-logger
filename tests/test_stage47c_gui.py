"""Focused offline coverage for the independent Auto reset-only OBS policy."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from gnss_logger import application as api
from gnss_logger.gui.preferences import default_preferences, validate_preferences, PreferencesStore
from gnss_logger.gui.pages.recording import RecordingPage
from gnss_logger.gui.pages.settings import SettingsPage
from gnss_logger.gui.receiver_coordinator import ReceiverCoordinator
from gnss_logger.gui.receivers import ReceiverBackend, MockReceiverBackend
from gnss_logger.gui.main_window import MainWindow
from gnss_logger.gui.settings_bridge import SettingsBridge


class PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_old_preferences_merge_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as root:
            defaults = default_preferences(root, mock=True)
            old = default_preferences(root, mock=True)
            del old['recording']['auto_reset_obs_without_nav']
            path = Path(root) / 'prefs.json'
            path.write_text(json.dumps(old), encoding='utf-8')
            store = PreferencesStore(path, defaults)
            values = store.load()
            self.assertFalse(values['recording']['auto_reset_obs_without_nav'])
            self.assertFalse(store.warnings)
            for enabled in (True, False):
                values['recording']['auto_reset_obs_without_nav'] = enabled
                store.save(values)
                self.assertEqual(store.load()['recording']['auto_reset_obs_without_nav'], enabled)
            values['recording']['auto_reset_obs_without_nav'] = 1
            with self.assertRaises(ValueError):
                validate_preferences(values)

    def test_settings_and_recording_defaults_and_active_lock(self):
        page = RecordingPage(mock=True, operational=True)
        settings = SettingsPage(operational=True)
        c = ReceiverCoordinator(SimpleNamespace(is_mock=True))
        try:
            self.assertFalse(page.auto_reset_obs_without_nav.isChecked())
            values = default_preferences(mock=True)
            settings.set_preferences(values)
            self.assertFalse(settings.auto_reset_obs_without_nav.isChecked())
            settings.auto_reset_obs_without_nav.setChecked(True)
            self.assertTrue(settings.preferences()['recording']['auto_reset_obs_without_nav'])
            profile = SimpleNamespace(allow_obs_without_nav=False)
            self.assertTrue(c.configure_auto(profile, True, auto_reset_obs_without_nav=True))
            c._handle = object()
            page.apply_state(c.view())
            self.assertFalse(page.auto_reset_obs_without_nav.isEnabled())
            self.assertFalse(c.configure_auto(auto_reset_obs_without_nav=False))
            self.assertTrue(c._auto_reset_obs_without_nav)
            self.assertFalse(profile.allow_obs_without_nav)
            c._handle = None
            c.configure_auto()
            page.apply_state(c.view())
            self.assertTrue(page.auto_reset_obs_without_nav.isEnabled())
            self.assertFalse(c._auto_reset_obs_without_nav)
        finally:
            c._housekeeping.stop()
            c.deleteLater()
            page.deleteLater()
            settings.deleteLater()

    def test_provider_only_passes_new_keyword_when_true(self):
        value, profile = object(), object()
        backend = ReceiverBackend()
        with patch.object(api, 'RecordingHandle') as handle:
            backend.create_recording(value)
            handle.assert_called_once_with(value)
            handle.reset_mock()
            backend.create_recording(value, conversion_settings=profile, auto_reset_obs_without_nav=True)
            handle.assert_called_once_with(value, conversion_settings=profile, auto_reset_obs_without_nav=True)

    def test_coordinator_rejects_nonbool_policy_before_mutation(self):
        c = ReceiverCoordinator(SimpleNamespace(is_mock=True))
        profile = SimpleNamespace(allow_obs_without_nav=True)
        try:
            for initial in (False, True):
                c.configure_auto(profile, True, auto_reset_obs_without_nav=initial)
                for invalid in ('false', 'true', 0, 1, None, [], {}):
                    with self.subTest(initial=initial, invalid=invalid):
                        with self.assertRaisesRegex(ValueError, 'must be boolean'):
                            c.configure_auto(object(), False, auto_reset_obs_without_nav=invalid)
                        self.assertIs(c._auto_settings, profile)
                        self.assertTrue(c._auto_enabled)
                        self.assertIs(c._auto_reset_obs_without_nav, initial)
                        self.assertTrue(profile.allow_obs_without_nav)
        finally:
            c._housekeeping.stop()
            c.deleteLater()

    def test_coordinator_default_preserves_old_provider_protocol(self):
        backend = SimpleNamespace(is_mock=True, create_recording=Mock(side_effect=ValueError('sentinel')))
        c = ReceiverCoordinator(backend)
        try:
            c.binding = api.DeviceBinding('ZED-F9P', 1, 1, usb_location='test')
            c.selected_device = 'TEST'
            params = dict(output=Path(tempfile.gettempdir()).resolve(), seconds=1)
            c.start_recording(params)
            self.assertEqual(backend.create_recording.call_args.kwargs, {})
            profile = SimpleNamespace(allow_obs_without_nav=False)
            c.configure_auto(profile, False, auto_reset_obs_without_nav=True)
            c.start_recording(params)
            self.assertEqual(backend.create_recording.call_args.kwargs,
                             dict(conversion_settings=profile, auto_reset_obs_without_nav=True))
            self.assertFalse(profile.allow_obs_without_nav)
        finally:
            c._housekeeping.stop()
            c.deleteLater()

    def test_mock_confinement_still_precedes_handle_creation(self):
        with tempfile.TemporaryDirectory() as root:
            backend = MockReceiverBackend()
            backend.mock_root = Path(root) / 'confined'
            settings = SimpleNamespace(station='MOCK', output=Path(root), daily_root=None, user_root=None)
            with patch.object(api, 'RecordingHandle') as handle, self.assertRaises(ValueError):
                backend.create_recording(settings, auto_reset_obs_without_nav=True)
            handle.assert_not_called()

    def test_obs_only_is_explicitly_incomplete(self):
        page = RecordingPage(mock=True, operational=True)
        try:
            page.render_auto_result(dict(conversion={'status': 'COMPLETED'},
                                         segments=[{'status': 'OBS_ONLY'}], exit_code=0))
            self.assertIn('OBS_ONLY', page.auto_details.text())
            self.assertIn('неполный результат', page.auto_details.text())
        finally:
            page.deleteLater()

    def test_frozen_cumulative_schema_visible_after_later_success(self):
        page = RecordingPage(mock=True, operational=True)
        c = ReceiverCoordinator(SimpleNamespace(is_mock=True))
        try:
            profile = SimpleNamespace(allow_obs_without_nav=True)
            c.configure_auto(profile, auto_reset_obs_without_nav=True)
            c._auto_snapshot = dict(policy={'auto_reset_obs_without_nav': True,
                'allow_obs_without_nav': False}, ledger_stats=dict(epochs=dict(
                    rawx_epochs=31, validated_obs_epochs=29, published_obs_epochs=27),
                    epoch_evidence_artifacts={'rawx_epochs': 2}),
                obs_only_incomplete=True, last_status='SUCCESS')
            page.apply_state(c.view())
            for value in ('source RAWX=31', 'validated OBS=29', 'published OBS=27',
                          'OBS_ONLY', 'неполный результат', 'auto_reset_obs_without_nav'):
                self.assertIn(value, page.auto_accounting.text())
            self.assertIn('epoch_evidence_artifacts', page.auto_status.text())
            self.assertIn('"allow_obs_without_nav": false', page.auto_status.text())
            self.assertTrue(profile.allow_obs_without_nav)
        finally:
            c._housekeeping.stop()
            c.deleteLater()
            page.deleteLater()

    def test_main_window_start_and_bridge_restore_wire_policy(self):
        page = RecordingPage(mock=True, operational=True)
        c = ReceiverCoordinator(SimpleNamespace(is_mock=True))
        try:
            values = default_preferences(mock=True)['recording']
            values['auto_reset_obs_without_nav'] = True
            bridge = SimpleNamespace(_pending_recording=values,
                window=SimpleNamespace(recording=page, coordinator=c))
            SettingsBridge.apply_recording_if_idle(bridge)
            self.assertTrue(page.auto_reset_obs_without_nav.isChecked())
            page.auto_configured.setChecked(True)
            page.daily_enabled.setChecked(True)
            profile = SimpleNamespace(executable=Path(__file__), output_root=Path(__file__).parent,
                                      allow_obs_without_nav=False)
            coord = SimpleNamespace(view=lambda: {'can_start': True}, configure_auto=Mock(),
                                    start_recording=Mock(return_value=False))
            window = SimpleNamespace(_baud_changed=lambda: True, coordinator=coord, recording=page,
                conversion=SimpleNamespace(conversion_settings=lambda: profile),
                conversion_backend=SimpleNamespace(is_mock=False), _error=Mock(), tr=lambda x: x)
            MainWindow._start_recording(window)
            coord.configure_auto.assert_called_once_with(profile, False, auto_reset_obs_without_nav=True)
            self.assertFalse(profile.allow_obs_without_nav)
            window._error.assert_not_called()
        finally:
            c._housekeeping.stop()
            c.deleteLater()
            page.deleteLater()
