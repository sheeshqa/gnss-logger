import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication
from gnss_logger.gui.preferences import PreferencesStore, default_preferences, validate_preferences
from gnss_logger.gui.pages.recording import RecordingPage
from gnss_logger.gui.pages.settings import SettingsPage
from gnss_logger.gui.pages.conversion import ConversionPage
from gnss_logger.gui.settings_bridge import SettingsBridge
from gnss_logger.gui.receivers import MockReceiverBackend
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings


class Stage47GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_old_preferences_merge_and_explicit_none_roundtrip(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            defaults = default_preferences(root, mock=True)
            path = root / 'preferences.json'
            path.write_text(json.dumps({'schema_version': 1, 'recording': {'baud': 9600}}))
            store = PreferencesStore(path, defaults)
            values = store.load()
            self.assertEqual(values['recording']['user_root'], str(root / 'data/recordings'))
            self.assertIsNone(values['recording']['daily_root'])
            values['recording']['user_root'] = None
            store.save(values)
            self.assertIsNone(PreferencesStore(path, defaults).load()['recording']['user_root'])
            with self.assertRaises(ValueError):
                validate_preferences({'recording': {'user_root': 'relative'}}, defaults)

    def test_forms_and_mock_confinement(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            defaults = default_preferences(root, mock=True)
            settings = SettingsPage(operational=True)
            settings.set_preferences(defaults)
            self.assertEqual(settings.preferences()['recording']['user_root'], str(root / 'data/recordings'))
            settings.user_root.clear()
            self.assertIsNone(settings.preferences()['recording']['user_root'])
            page = RecordingPage(mock=True, operational=True, mock_root=root)
            self.assertEqual(page.record_parameters()['user_root'], root / 'data/recordings')
            self.assertIsNone(page.record_parameters()['daily_root'])
            page.user_root.clear()
            self.assertIsNone(page.record_parameters()['user_root'])
            page.user_root.setText('relative')
            with self.assertRaises(ValueError):
                page.record_parameters()
            bridge = SimpleNamespace(window=SimpleNamespace(mock_root=root), tr=lambda value: value)
            values = default_preferences(root, mock=True)
            values['recording']['user_root'] = str(root.parent / 'outside')
            with self.assertRaises(ValueError):
                SettingsBridge._confine(bridge, values)
            backend = MockReceiverBackend()
            backend.mock_root = root
            binding = DeviceBinding('ZED-F9P', 1, 1, usb_location='mock')
            record = RecordSettings(root / 'runs', 'mock', binding, 60, station='MOCK',
                                    user_root=root.parent / 'outside')
            with self.assertRaises(ValueError):
                backend.create_recording(record)
            settings.deleteLater()
            page.deleteLater()

    def test_manual_conversion_requests_human_names(self):
        with TemporaryDirectory() as temp:
            page = ConversionPage(operational=True, mock=True, mock_root=Path(temp))
            page.source.setText(str(Path(temp).resolve() / 'input.ubx'))
            self.assertTrue(page.conversion_request().human_names)
            page.deleteLater()
