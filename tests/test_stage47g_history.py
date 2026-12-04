"""History presentation uses owned metadata, never filename-derived identity."""
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from dataclasses import replace

from gnss_logger.application.history import HistoryService
import test_stage23_projection as projection_fixtures


class HumanHistoryTests(TestCase):
    run_record = projection_fixtures.ProjectionTests.run_record
    midnight = projection_fixtures.ProjectionTests.midnight

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        controller, _, manifest, _, _ = self.run_record(root=self.root)
        self.directory = controller.directory
        self.history = HistoryService([self.root / 'internal/runs'], [])
        self.manifest = manifest

    def test_legacy_roles_preserve_identity_integrity_and_presence(self):
        session = self.history.list_sessions()[0]
        self.assertEqual(session['session_key'], str(self.directory))
        self.assertTrue(session['display_label'])
        self.assertIn('PRIMARY', {a['role'] for a in session['artifacts']})
        self.assertEqual(session['recorded_integrity'], 'VERIFIED')
        Path(session['artifacts'][0]['path']).unlink()
        refreshed = self.history.list_sessions()[0]
        self.assertFalse(refreshed['artifacts'][0]['present'])
        self.assertEqual(refreshed['recorded_integrity'], 'VERIFIED')
        self.assertFalse(refreshed['independently_verified'])

    def test_invalid_layout_is_diagnostic_and_never_redirects_navigation(self):
        value = dict(schema_id='gnss_logger.data_layout', schema_version=1,
                     run_id='injected', attempt_id=self.manifest['attempt_id'],
                     session_directory=str(self.root / 'injected'), base='injected')
        (self.directory / 'layout.json').write_text(json.dumps(value), encoding='utf-8')
        session = self.history.list_sessions()[0]
        self.assertIsNone(session['layout'])
        self.assertNotEqual(session['display_label'], 'injected')
        self.assertNotIn('user_session', session['paths'])
        self.assertTrue(any('Layout ownership conflict' in d['message'] for d in session['diagnostics']))

    def test_operation_json_keeps_all_repeats(self):
        artifact = self.history.list_sessions()[0]['artifacts'][0]['metadata']
        output = self.root / 'conversions'
        output.mkdir()
        for index in range(2):
            directory = output / str(index)
            directory.mkdir()
            value = dict(schema_id='gnss_logger.conversion', schema_version=2,
                         operation_id=str(index), status='SUCCESS', segments=[dict(
                         status='SUCCESS', source=artifact, published_outputs={})])
            (directory / 'operation.json').write_text(json.dumps(value), encoding='utf-8')
        history = HistoryService([self.root / 'internal/runs'], [output])
        self.assertEqual(len(history.list_sessions()[0]['conversions']), 2)
        self.assertEqual(history.diagnostics, [])

    def test_writer_descriptor_and_sidecar_whitelist(self):
        root = self.root / 'human'
        factory = projection_fixtures.RecordSettings
        def settings(*args, **kwargs):
            return replace(factory(*args, **kwargs), user_root=root / 'data')
        with patch.object(projection_fixtures, 'RecordSettings', settings):
            controller, _, _, _, _ = self.run_record(root=root)
        history = HistoryService([root / 'internal/runs'], [root / 'data'])
        session = history.list_sessions()[0]
        self.assertIsNotNone(session['layout'], session['diagnostics'])
        self.assertEqual(session['display_label'], controller.layout.base)
        self.assertTrue(any(a['segment_index'] for a in session['artifacts']))
        self.assertFalse(any('session.json' in d['path'] for d in history.diagnostics), history.diagnostics)
        descriptor = controller.directory / 'layout.json'
        value = json.loads(descriptor.read_text(encoding='utf-8'))
        value['artifacts'][0]['path'] = str(root / 'outside.ubx')
        descriptor.write_text(json.dumps(value), encoding='utf-8')
        rejected = history.list_sessions()[0]
        self.assertIsNone(rejected['layout'])
        self.assertTrue(any('locator conflict' in d['message'] for d in rejected['diagnostics']))
        sidecar = Path(value['session_directory']) / 'session.json'
        value['schema_version'] = 999
        sidecar.write_text(json.dumps(value), encoding='utf-8')
        history.list_conversions()
        self.assertTrue(any(d['path'] == str(sidecar) and 'Unsupported layout schema' in d['message']
                            for d in history.diagnostics))

    def test_frozen_unknown_layout_accepts_later_observed_identity(self):
        from gnss_logger.recording.layout import SessionLayout
        root = self.root / 'unknown'
        factory = projection_fixtures.RecordSettings
        def settings(*args, **kwargs):
            return replace(factory(*args, **kwargs), user_root=root / 'data')
        # Freeze the naming snapshot before accepting the receiver identity;
        # real recording metadata still records the observed model normally.
        with patch.object(projection_fixtures, 'RecordSettings', settings), \
                patch.object(SessionLayout, 'identify', lambda layout, model: layout.freeze()):
            controller, _, _, _, _ = self.run_record(root=root)
        history = HistoryService([root / 'internal/runs'], [])
        session = history.list_sessions()[0]
        self.assertEqual(session['model'], 'ZED-F9P')
        self.assertIsNotNone(session['layout'], session['diagnostics'])
        self.assertIsNone(session['layout']['model'])
        self.assertIn('_UNKNOWN_UNDATED', session['display_label'])
        descriptor = controller.directory / 'layout.json'
        value = json.loads(descriptor.read_text(encoding='utf-8'))
        value['model'] = 'ZED-X20P'
        descriptor.write_text(json.dumps(value), encoding='utf-8')
        self.assertIsNone(history.list_sessions()[0]['layout'])
