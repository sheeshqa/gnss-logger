"""Shutdown cancellation boundaries with real coordinators, synthetic I/O only."""
import json
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import test_stage44_integration as gui
import test_stage47e_gui as archives
from gnss_logger.session import file_fingerprint


@unittest.skipUnless(gui.HAS_QT, 'Optional GUI extra is not installed')
class ShutdownTests(unittest.TestCase):
    setUpClass = classmethod(gui.IntegrationTests.setUpClass.__func__)
    setUp = gui.IntegrationTests.setUp
    tearDown = gui.IntegrationTests.tearDown
    wait = gui.IntegrationTests.wait
    _previous_archive = archives.Stage47eGuiTests._previous_archive
    _start_window_recording = archives.Stage47eGuiTests._start_window_recording
    _counts = archives.Stage47eGuiTests._counts
    _assert_recording_advances = archives.Stage47eGuiTests._assert_recording_advances
    _select_file = archives.Stage47eGuiTests._select_file
    _gated_invoke = archives.Stage47eGuiTests._gated_invoke

    def test_cancel_close_keeps_recording_and_manual_then_confirmed_exit_drains(self):
        with patch('serial.Serial', side_effect=AssertionError('physical COM open')):
            archive = self._previous_archive()
            fingerprint = file_fingerprint(archive)
            window, handle = self._start_window_recording()
            self._select_file(window, archive)
            entered, release = Event(), Event()
            try:
                with patch.object(self.backend, 'invoke',
                                  side_effect=self._gated_invoke(entered, release)):
                    window._run_conversion()
                    self.wait(entered.is_set)
                    # This tests the operations-close dialog, not the separate
                    # unsaved-profile/save-as workflow altered by the fixture.
                    with patch.object(window.settings_bridge, 'confirm_close', return_value=True), \
                            patch.object(gui.QMessageBox, 'question',
                                      return_value=gui.QMessageBox.StandardButton.Cancel) as question:
                        window.close()
                        question.assert_called_once()
                    self.assertFalse(window._close_requested)
                    self.assertFalse(window.coordinator.closing)
                    self.assertFalse(window.conversion_coordinator.closing)
                    self.assertTrue(window.conversion_coordinator.busy)
                    self.assertFalse(window.conversion_coordinator.view()['cancel_requested'])
                    self._assert_recording_advances(window, handle, self._counts(handle))
                    with patch.object(window.settings_bridge, 'confirm_close', return_value=True), \
                            patch.object(gui.QMessageBox, 'question',
                                      return_value=gui.QMessageBox.StandardButton.Yes):
                        window.close()
                    self.wait(lambda: window.coordinator.shutdown_complete and
                              window.conversion_coordinator.shutdown_complete and
                              window.history_coordinator.shutdown_complete and
                              window.settings_bridge.shutdown_complete)
            finally:
                release.set()
            self.assertEqual(window.latest_record_report['registration'], 'STOPPED_COMPLETE')
            manifest = handle.controller.directory/'manifest.json'
            self.assertTrue(manifest.is_file())
            self.assertEqual(window.conversion_coordinator.result['status'], 'INTERRUPTED')
            self.assertFalse(window.conversion_coordinator.result['segments'][0].get('published_outputs'))
            self.assertEqual(file_fingerprint(archive), fingerprint)
            self.assertFalse(list(self.root.rglob('.convbin-*')))
            primary = next(row for row in json.loads(manifest.read_text(encoding='utf-8'))['artifacts']
                           if row['kind'] == 'PRIMARY')
            self.assertEqual(file_fingerprint(Path(primary['path'])),
                             dict(bytes=primary['bytes'], sha256=primary['sha256']))
