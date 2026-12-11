"""Actual mock controller/projection integration; no serial device access."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_stage2_record import Clock, ScriptReader, USB, identity, START
from gnss_logger.mock import synthetic_epoch, synthetic_nav
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
from gnss_logger.recording.controller import RecordController
from gnss_logger.recording.layout import read_layout
from gnss_logger.session import file_fingerprint


class RecordingLayoutTests(unittest.TestCase):
    def record(self, steps, daily=True, user=True, model='ZED-F9P', **options):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        clock = Clock()
        readers = []
        def factory(settings, connection):
            reader = ScriptReader(connection, steps, clock)
            readers.append(reader)
            return reader
        settings = RecordSettings(root/'internal', 'COM_TEST',
            DeviceBinding(model, USB['vid'], USB['pid'], usb_location=USB['usb_location']),
            1000, station='GNSS', daily_root=root/'legacydaily' if daily else None,
            user_root=root/'user' if user else None)
        on_segment = options.pop('on_segment', None)
        controller = RecordController(reader_factory=factory, clock=clock, sync_interval=.01,
                                      identity_timeout=1000, **options)
        controller.on_segment = on_segment
        report = controller.run(settings)
        manifest = read_layout(controller.directory/'manifest.json')
        original = readers[0].returned
        self.assertEqual(Path(controller.artifacts[0]['path']).read_bytes(), original)
        self.assertEqual(report['accounting']['unarchived'], 0)
        return root, controller, report, manifest

    def steps(self):
        return [(0, identity()+synthetic_nav())] + [
            (i+1, synthetic_epoch(START+timedelta(seconds=i))+synthetic_nav()) for i in range(4)]

    def test_primary_only_root_does_not_enable_projection(self):
        root, controller, report, manifest = self.record(self.steps(), daily=False)
        self.assertIsNone(controller.projection)
        self.assertEqual(manifest['schema_version'], 1)
        self.assertEqual(manifest['exit_code'], 0, report)
        value = read_layout(controller.directory/'layout.json')
        self.assertEqual(value['reference_utc'], START.isoformat())
        self.assertEqual(len(value['artifacts']), 1)
        self.assertEqual(value['artifacts'][0]['stem'], 'GNSS_ZED-F9P_20261027_000000_primary_p001')
        self.assertFalse(list((root/'user'/'.staging').rglob('*.ubx*')))

    def test_confirmed_midnight_candidate_names_session_despite_undated_bridge(self):
        first = START - timedelta(seconds=1)
        for daily in (False, True):
            with self.subTest(daily=daily):
                steps = [(0, identity()), (1, synthetic_epoch(first)),
                         (7, synthetic_nav()), (8, synthetic_epoch(START)),
                         (9, synthetic_epoch(START + timedelta(seconds=1)))]
                _, controller, report, manifest = self.record(steps, daily=daily)
                value = read_layout(controller.directory/'layout.json')
                self.assertEqual(value['reference_utc'], first.isoformat(), report)
                self.assertEqual(value['base'], 'GNSS_ZED-F9P_20261026_235959')
                self.assertEqual(value['time_confidence'], 'two_consistent_rawx')
                self.assertEqual(manifest['exit_code'], 0, report)
                if daily:
                    segments = [a for a in value['artifacts'] if a['role'] != 'PRIMARY']
                    self.assertTrue(any(a['role'] == 'UNDATED' for a in segments))

    def test_projection_descriptor_precedes_callback_and_replays_prefix(self):
        callbacks = []
        def capture(record):
            # Locate descriptor from physical segment path: session/ubx/segments/file.
            session = Path(record['path']).parents[2]
            value = read_layout(session/'session.json')
            callbacks.append((record, value))
            self.assertTrue(any(a['artifact_id'] == record['artifact_id'] for a in value['artifacts']))
        root, controller, report, manifest = self.record(self.steps(), on_segment=capture)
        self.assertEqual(manifest['exit_code'], 0, report)
        self.assertTrue(report['projection']['finished'])
        self.assertTrue(callbacks)
        self.assertFalse((root/'legacydaily').exists())
        value = read_layout(controller.directory/'layout.json')
        segments = [a for a in value['artifacts'] if a['role'] != 'PRIMARY']
        self.assertEqual([a['index'] for a in segments], list(range(1, len(segments)+1)))
        self.assertTrue(segments[0]['stem'].endswith('_undated_s001'))
        self.assertTrue(any(a['stem'].endswith('_s002') for a in segments))
        for artifact in value['artifacts']:
            self.assertEqual(file_fingerprint(artifact['path']), {k:artifact[k] for k in ('bytes','sha256')})
        # Exact projection ranges reconstruct segments, excluding opaque bytes.
        original = Path(controller.artifacts[0]['path']).read_bytes()
        ranges = [json.loads(line) for line in (controller.directory/'projection-ranges.jsonl').read_text().splitlines()]
        for artifact in segments:
            reconstructed = b''.join(original[r['start']:r['end']] for r in ranges if r['artifact_id'] == artifact['artifact_id'])
            self.assertEqual(Path(artifact['path']).read_bytes(), reconstructed)

    def test_no_anchor_freezes_explicit_undated(self):
        _, controller, report, manifest = self.record([(0, identity()+synthetic_nav())], daily=False)
        value = read_layout(controller.directory/'layout.json')
        self.assertIsNone(value['reference_utc'])
        self.assertEqual(value['model'], 'ZED-F9P')
        self.assertIn('_UNDATED_primary_p001', Path(controller.artifacts[0]['path']).name)

    def test_identity_mismatch_never_names_selected_model(self):
        _, controller, report, manifest = self.record(self.steps(), daily=False, model='ZED-X20P')
        value = read_layout(controller.directory/'layout.json')
        self.assertIsNone(value['model'])
        self.assertIsNone(value['reference_utc'])
        self.assertIn('_UNKNOWN_UNDATED_', Path(controller.artifacts[0]['path']).name)
        self.assertEqual(manifest['exit_code'], 1)

    def test_none_keeps_legacy_paths(self):
        root, controller, report, manifest = self.record(self.steps(), user=False)
        self.assertFalse((controller.directory/'layout.json').exists())
        self.assertTrue((root/'legacydaily').exists())
        self.assertIn(controller.directory, Path(controller.artifacts[0]['path']).parents)

    def test_cli_user_root_is_optional_and_independent_of_daily(self):
        import argparse
        from gnss_logger.recording.cli import add_commands
        parser = argparse.ArgumentParser()
        add_commands(parser.add_subparsers(dest='command'), float)
        arguments = ['record', '--output', 'internal', '--port', 'COM_TEST', '--model',
                     'ZED-F9P', '--vid', '1', '--pid', '2', '--usb-serial', 'test', '--seconds', '1']
        legacy = parser.parse_args(arguments)
        named = parser.parse_args(arguments + ['--user-root', 'user'])
        self.assertIsNone(legacy.user_root)
        self.assertEqual(named.user_root, Path('user'))
        self.assertIsNone(named.daily_root)

    def test_post_move_descriptor_failures_keep_real_manifest_locator(self):
        from gnss_logger.recording.layout import SessionLayout
        original_save = SessionLayout.save
        def fail_primary_save(layout):
            if any(a['role'] == 'PRIMARY' for a in layout.artifacts):
                raise OSError('injected descriptor save failure after move')
            return original_save(layout)
        for operation, replacement in (
                ('register', lambda *args: (_ for _ in ()).throw(OSError('injected register failure after move'))),
                ('save', fail_primary_save)):
            with self.subTest(operation=operation), patch.object(SessionLayout, operation, replacement):
                _, controller, report, manifest = self.record(self.steps(), daily=False)
            primary = manifest['artifacts'][0]
            self.assertEqual(manifest['exit_code'], 1)
            self.assertTrue(Path(primary['path']).exists())
            self.assertNotIn('.staging', Path(primary['path']).parts)
            self.assertEqual(file_fingerprint(primary['path']), {k:primary[k] for k in ('bytes','sha256')})
            self.assertTrue(any(e['component'] == 'layout_primary' for e in report['extensions']['gnss_logger.recording']['errors']))
