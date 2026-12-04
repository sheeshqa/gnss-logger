"""Human conversion layout with a fake invoker; no hardware or native binary."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import test_stage31_conversion as fixtures
import test_stage23_projection as projection_fixtures
from test_stage2_record import Clock, ScriptReader, USB
from gnss_logger.recording.contracts import RecordSettings, DeviceBinding
from gnss_logger.recording.controller import RecordController
from gnss_logger.recording.layout import read_layout
from gnss_logger.conversion.config import load
from gnss_logger.conversion.naming import reserve_operation, owned_naming, _canonical_context
from gnss_logger.conversion.selection import Source, select
from gnss_logger.conversion.service import ConversionRequest, execute


UTC = '2026-12-03T01:02:03+00:00'


class HumanConversionTests(unittest.TestCase):
    setUp = fixtures.ConversionTests.setUp

    def invoke(self, args, cwd, timeout, cancel=None):
        self.calls.append(args)
        if args[-1] == '--version':
            text = 'RTKLIB fixture'
        elif len(args) == 1 or args[-1] == '--help':
            text = self.help
        else:
            text = ''
            if self.obs is not None and '-o' in args:
                (Path(cwd)/'output.obs').write_text(self.obs, encoding='ascii')
            if self.nav is not None and '-n' in args:
                (Path(cwd)/'output.nav').write_text(self.nav, encoding='ascii')
        return dict(returncode=0, timed_out=False, stdout=text, stderr='')

    def run_conversion(self, sources=None, **options):
        request = ConversionRequest(config=self.config, human_names=True, **options)
        with patch('gnss_logger.conversion.service.utc_now', return_value=UTC):
            return execute(request, sources=sources if sources is not None else [Source(self.source)],
                           invoke_call=self.invoke)

    def test_external_exact_stem_and_receipt(self):
        report = self.run_conversion()
        self.assertEqual(report['exit_code'], 0)
        root = Path(report['output_directory'])
        self.assertEqual(root.relative_to(self.output).as_posix(),
                         'external/2026/12/convert_20261203_010203_o001')
        self.assertEqual(Path(report['report_path']).name, 'operation.json')
        segment = report['segments'][0]
        self.assertEqual(Path(segment['outputs']['obs']).name, self.source.stem+'.obs')
        self.assertEqual(Path(segment['result_path']).name, self.source.stem+'.conversion.json')
        self.assertIsNone(segment['source']['naming'])
        self.assertIsNone(segment['source']['receiver_model'])
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(len(list(root.rglob('*.obs'))), 1)
        self.assertEqual(len(list(root.rglob('*.nav'))), 1)
        self.assertEqual(json.loads(Path(report['report_path']).read_text()), json.loads(json.dumps(report)))

    def test_same_second_repeats_are_distinct(self):
        first, second = self.run_conversion(), self.run_conversion()
        self.assertEqual(first['exit_code'], 0)
        self.assertEqual(second['exit_code'], 0)
        self.assertNotEqual(first['operation_id'], second['operation_id'])
        self.assertTrue(second['output_directory'].endswith('_o002'))
        self.assertEqual(len(list(self.output.rglob('*.obs'))), 2)

    def test_duplicate_external_stems_are_isolated(self):
        other = self.root/'other'/self.source.name
        other.parent.mkdir()
        other.write_bytes(self.original)
        report = self.run_conversion([Source(self.source), Source(other)])
        self.assertEqual(report['exit_code'], 0)
        paths = [Path(s['outputs']['obs']) for s in report['segments']]
        self.assertEqual(paths[0].name, paths[1].name)
        self.assertNotEqual(paths[0].parent, paths[1].parent)

    def test_dry_run_does_not_claim_or_publish(self):
        report = self.run_conversion(dry_run=True)
        self.assertEqual(report['status'], 'DRY_RUN')
        self.assertFalse(self.output.exists())

    def test_cancel_before_selection_gets_neutral_failure_directory(self):
        cancel = Event()
        cancel.set()
        report = execute(ConversionRequest(config=self.config, human_names=True),
                         cancel=cancel, invoke_call=self.invoke)
        self.assertEqual(report['status'], 'INTERRUPTED')
        self.assertIn('failed_operations', Path(report['report_path']).parts)

    def test_obs_only_keeps_one_physical_obs(self):
        self.nav = None
        report = self.run_conversion(allow_obs_without_nav=True)
        self.assertEqual(report['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION')
        self.assertEqual(len(list(self.output.rglob('*.obs'))), 1)
        self.assertFalse(list(self.output.rglob('*.nav')))

    def test_legacy_default_is_unchanged(self):
        report = execute(ConversionRequest(config=self.config), [Source(self.source)], invoke_call=self.invoke)
        self.assertEqual(Path(report['output_directory']).name, 'conversion-'+report['operation_id'])
        self.assertEqual(Path(report['report_path']).name, 'conversion-'+report['operation_id']+'.json')

    def test_claims_are_atomic_durable_and_own_operation_uuid(self):
        parent = self.root/'claims'
        def reserve(index):
            return reserve_operation(parent, f'{index:032x}', UTC)
        with ThreadPoolExecutor(max_workers=8) as pool:
            paths = list(pool.map(reserve, range(16)))
        self.assertEqual(len(set(paths)), 16)
        claims = [json.loads(p.read_text()) for p in (parent/'.operation-claims').glob('*.json')]
        self.assertEqual({c['operation_id'] for c in claims}, {f'{i:032x}' for i in range(16)})
        self.assertEqual({c['ordinal'] for c in claims}, set(range(1,17)))
        for path in paths:
            path.rmdir()
        self.assertTrue(reserve(20).name.endswith('_o017'))

    def test_occupied_directory_is_never_adopted(self):
        parent = self.root/'occupied'
        occupied = parent/'convert_20261203_010203_o001'
        occupied.mkdir(parents=True)
        marker = occupied/'foreign.txt'
        marker.write_text('foreign')
        destination = reserve_operation(parent, '1'*32, UTC)
        self.assertTrue(destination.name.endswith('_o002'))
        self.assertEqual(marker.read_text(), 'foreign')

    def test_flag_is_strict_bool(self):
        with self.assertRaises(ValueError):
            ConversionRequest(human_names=1)

    def test_cli_human_names_flag_is_opt_in(self):
        from gnss_logger.cli import parser
        for extra, expected in (([], False), (['--human-names'], True)):
            with self.subTest(arguments=extra):
                args = parser().parse_args(['convert', '--input', str(self.source)]+extra)
                self.assertIs(args.human_names, expected)
                self.assertIs(ConversionRequest.from_args(args).human_names, expected)

    def record_owned(self, callback=None):
        clock = Clock()
        steps = projection_fixtures.ProjectionTests().midnight()
        settings = RecordSettings(self.root/'internal/runs', 'COM_TEST',
            DeviceBinding('ZED-F9P', USB['vid'], USB['pid'], usb_location=USB['usb_location']),
            8, daily_root=self.root/'data', user_root=self.root/'user')
        controller = RecordController(reader_factory=lambda s,c: ScriptReader(c, steps, clock),
            clock=clock, sync_interval=.01, identity_timeout=1000)
        controller.on_segment = callback
        report = controller.run(settings)
        manifest = json.loads((controller.directory/'manifest.json').read_text())
        self.assertEqual(manifest['exit_code'], 0, report)
        return controller

    def test_owned_descriptor_automatically_enables_human_layout(self):
        controller = self.record_owned()
        report = execute(ConversionRequest(config=self.config, run_id=controller.run_id), invoke_call=self.invoke)
        self.assertEqual(report['exit_code'], 0, report['errors'])
        layout = read_layout(controller.directory/'layout.json')
        relative = Path(layout['session_directory']).relative_to(Path(layout['user_root']))
        self.assertEqual(Path(report['output_directory']).parent, self.output/relative)
        for segment in report['segments']:
            if segment['status'] != 'SKIPPED':
                self.assertEqual(Path(segment['outputs']['obs']).stem, Path(segment['source']['path']).stem)
            self.assertEqual(segment['source']['naming']['model'], 'ZED-F9P')

    def test_live_auto_descriptor_before_terminal_manifest(self):
        reports = []
        def closed(artifact):
            directory = self.root/'internal/runs'/artifact['run_id']/'attempts'/artifact['attempt_id']
            self.assertFalse((directory/'manifest.json').exists())
            source = Source(Path(artifact['path']), run_id=artifact['run_id'], attempt_id=artifact['attempt_id'],
                            artifact_id=artifact['artifact_id'], size=artifact['bytes'], sha256=artifact['sha256'],
                            utc_day=artifact['utc_day'])
            reports.append(self.run_conversion([source]))
        self.record_owned(closed)
        self.assertTrue(reports)
        for report in reports:
            self.assertEqual(report['errors'], [])
            self.assertIsNotNone(report['segments'][0]['source']['naming'])
            self.assertNotIn('external', Path(report['output_directory']).parts)

    def test_tampered_descriptor_fingerprint_is_rejected(self):
        controller = self.record_owned()
        path = controller.directory/'layout.json'
        layout = read_layout(path)
        for item in layout['artifacts']:
            item['sha256'] = '0'*64
        path.write_text(json.dumps(layout))
        report = execute(ConversionRequest(config=self.config, run_id=controller.run_id, human_names=True),
                         invoke_call=self.invoke)
        self.assertEqual(report['status'], 'FAILED')
        self.assertIn('authoritative fingerprint', str(report['errors']))
        self.assertFalse(self.calls)

    def test_external_path_inside_user_root_does_not_acquire_ownership(self):
        controller = self.record_owned()
        layout = read_layout(controller.directory/'layout.json')
        source = next(Path(a['path']) for a in layout['artifacts'] if a['role'] == 'DAILY')
        report = self.run_conversion([Source(source)])
        self.assertIsNone(report['segments'][0]['source']['naming'])
        self.assertIn('external', Path(report['output_directory']).parts)

    def test_primary_retains_distinct_primary_role_and_stem(self):
        controller = self.record_owned()
        manifest = json.loads((controller.directory/'manifest.json').read_text())
        primary = manifest['artifacts'][0]
        source = Source(Path(primary['path']), run_id=controller.run_id, attempt_id=controller.attempt_id,
                        artifact_id=primary['artifact_id'], sha256=primary['sha256'], size=primary['bytes'])
        report = self.run_conversion([source])
        self.assertEqual(report['exit_code'], 0, report['errors'])
        segment = report['segments'][0]
        self.assertEqual(segment['source']['naming']['role'], 'PRIMARY')
        self.assertTrue(Path(segment['outputs']['obs']).stem.endswith('_primary_p001'))

    def test_mixed_owned_and_external_batch_has_per_source_directories(self):
        controller = self.record_owned()
        sources = select(load(self.config), run_id=controller.run_id)
        owned = next(s for s in sources if s.utc_day is not None)
        report = self.run_conversion([owned, Source(self.source)])
        self.assertEqual(report['exit_code'], 0, report['errors'])
        self.assertIn('batches', Path(report['output_directory']).parts)
        parents = {Path(s['outputs']['obs']).parent for s in report['segments']}
        self.assertEqual(len(parents), 2)
        self.assertIsNone(report['segments'][1]['source']['naming'])

    def test_same_user_output_root_places_results_in_session_rinex(self):
        controller = self.record_owned()
        layout = read_layout(controller.directory/'layout.json')
        settings = replace(load(self.config), output_root=Path(layout['user_root']))
        report = execute(ConversionRequest(config=self.config, run_id=controller.run_id),
                         settings=settings, invoke_call=self.invoke)
        self.assertEqual(report['exit_code'], 0, report['errors'])
        self.assertEqual(Path(report['output_directory']).parent, Path(layout['session_directory'])/'rinex')

    def test_legacy_uuid_source_can_use_verified_descriptor_without_source_rename(self):
        controller = self.record_owned()
        descriptor = controller.directory/'layout.json'
        layout = read_layout(descriptor)
        item = next(a for a in layout['artifacts'] if a['role'] == 'DAILY')
        metadata = controller.directory/'artifacts'/(item['artifact_id']+'.json')
        row = json.loads(metadata.read_text())
        # Build a legacy UUID source fixture before invoking conversion.
        old_path = Path(item['path'])
        legacy_path = old_path.with_name(item['artifact_id']+'.ubx')
        old_path.rename(legacy_path)
        item['path'] = row['path'] = row['final_path'] = str(legacy_path)
        metadata.write_text(json.dumps(row))
        descriptor.write_text(json.dumps(layout))
        before = legacy_path.read_bytes()
        source = Source(legacy_path, run_id=controller.run_id, attempt_id=controller.attempt_id,
                        artifact_id=item['artifact_id'], size=item['bytes'], sha256=item['sha256'])
        report = self.run_conversion([source])
        self.assertEqual(report['exit_code'], 0, report['errors'])
        segment = report['segments'][0]
        self.assertEqual(Path(segment['outputs']['obs']).stem, item['stem'])
        self.assertEqual(segment['source']['naming']['original_source_path'], str(legacy_path))
        self.assertEqual(legacy_path.read_bytes(), before)
        self.assertFalse(old_path.exists())

    def test_tampered_naming_context_and_artifact_stems_are_rejected(self):
        controller = self.record_owned()
        settings = load(self.config)
        source = next(s for s in select(settings, run_id=controller.run_id) if s.utc_day is not None)
        descriptor = controller.directory/'layout.json'
        original = read_layout(descriptor)
        mutations = [
            ('station', 'OTHER'), ('model', 'ZED-X20P'), ('model', '../escape'),
            ('reference_utc', '2020-01-01T00:00:00+00:00'),
            ('reference_utc', '2026-01-01T00:00:00+08:00'),
            ('base', 'arbitrary'), ('base', ''),
            ('session_directory', str(Path(original['user_root'])/'arbitrary')),
            ('time_source', 'HOST'), ('time_confidence', 'guessed')]
        for key, value in mutations:
            with self.subTest(field=key, value=value):
                layout = json.loads(json.dumps(original))
                layout[key] = value
                descriptor.write_text(json.dumps(layout))
                with self.assertRaises(ValueError):
                    owned_naming(source, settings.runs_root)
        for key, value in [('stem', ''), ('stem', '../escape'), ('stem', 'arbitrary'), ('index', 999)]:
            with self.subTest(artifact_field=key, value=value):
                layout = json.loads(json.dumps(original))
                item = next(a for a in layout['artifacts'] if a['artifact_id'] == source.artifact_id)
                item[key] = value
                descriptor.write_text(json.dumps(layout))
                with self.assertRaises(ValueError):
                    owned_naming(source, settings.runs_root)
        descriptor.write_text(json.dumps(original))
        with self.assertRaises(ValueError):
            owned_naming(replace(source, receiver_model='ZED-X20P'), settings.runs_root)

    def test_immutable_unknown_and_undated_contexts_remain_valid(self):
        manifest = dict(parameters=dict(station='GNSS'), binding=dict(model='ZED-F9P'),
                        connections=[dict(connection_id='c', observed_model='ZED-F9P')])
        source = Source(self.source, receiver_model='ZED-F9P')
        for model in (None, 'ZED-F9P'):
            base = 'GNSS_'+(model or 'UNKNOWN')+'_UNDATED'
            layout = dict(station='GNSS', model=model, reference_utc=None, base=base,
                          user_root=str(self.root), session_directory=str(
                              self.root/'GNSS'/(model or 'UNKNOWN')/'undated'/base),
                          time_source='NONE', time_confidence='UNDATED', commit_state='PROVISIONAL')
            for terminal in (False, True):
                with self.subTest(model=model, terminal=terminal):
                    self.assertEqual(_canonical_context(layout, manifest, dict(connection_id='c'),
                                                        source, terminal), base)

    def test_file_picker_recognizes_exact_owned_primary_and_segment(self):
        controller = self.record_owned()
        layout = read_layout(controller.directory/'layout.json')
        for role in ('PRIMARY', 'DAILY'):
            with self.subTest(role=role):
                item = next(a for a in layout['artifacts'] if a['role'] == role)
                chosen = select(load(self.config), input_path=Path(item['path']))[0]
                self.assertEqual(chosen.run_id, controller.run_id)
                self.assertEqual(chosen.artifact_id, item['artifact_id'])
                self.assertEqual(chosen.naming['role'], role)
                report = execute(ConversionRequest(config=self.config, input=chosen.path), invoke_call=self.invoke)
                self.assertEqual(report['exit_code'], 0, report['errors'])
                self.assertNotIn('external', Path(report['output_directory']).parts)

    def test_file_picker_arbitrary_neighbor_stays_external(self):
        controller = self.record_owned()
        layout = read_layout(controller.directory/'layout.json')
        neighbor = Path(layout['session_directory'])/'ubx'/'segments'/'neighbor.ubx'
        neighbor.write_bytes(self.original)
        chosen = select(load(self.config), input_path=neighbor)[0]
        self.assertIsNone(chosen.run_id)
        self.assertIsNone(chosen.naming)

    def test_file_picker_forged_sidecar_cannot_grant_ownership(self):
        controller = self.record_owned()
        original = read_layout(controller.directory/'layout.json')
        sidecar = self.root/'session.json'
        mutations = [('schema_id', 'unknown'), ('run_id', '0'*32),
                     ('metadata_directory', str(self.root/'unregistered'))]
        for key, value in mutations:
            with self.subTest(field=key):
                forged = json.loads(json.dumps(original))
                forged[key] = value
                forged['session_directory'] = str(self.root)
                forged['artifacts'][0]['path'] = str(self.source)
                sidecar.write_text(json.dumps(forged))
                chosen = select(load(self.config), input_path=self.source)[0]
                self.assertIsNone(chosen.run_id)
                self.assertIsNone(chosen.naming)
        # Even registered IDs cannot map a different neighboring file to an artifact.
        forged = json.loads(json.dumps(original))
        forged['session_directory'] = str(self.root)
        forged['artifacts'][0]['path'] = str(self.source)
        sidecar.write_text(json.dumps(forged))
        self.assertIsNone(select(load(self.config), input_path=self.source)[0].naming)

    def test_file_picker_changed_owned_source_fingerprint_is_rejected(self):
        controller = self.record_owned()
        layout = read_layout(controller.directory/'layout.json')
        item = next(a for a in layout['artifacts'] if a['role'] == 'DAILY')
        path = Path(item['path'])
        path.write_bytes(path.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError, 'authoritative fingerprint'):
            select(load(self.config), input_path=path)

    def directory_alias(self, link, target):
        import os
        import subprocess
        if os.name == 'nt':
            result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(target, target_is_directory=True)
            self.addCleanup(link.unlink)

    def test_junction_claims_directory_is_rejected_without_target_writes(self):
        parent, target = self.root/'operations', self.root/'redirected'
        parent.mkdir()
        target.mkdir()
        self.directory_alias(parent/'.operation-claims', target)
        with self.assertRaises(ValueError):
            reserve_operation(parent, '1'*32, UTC, trusted_root=parent)
        self.assertEqual(list(target.iterdir()), [])

    def test_junction_nested_operation_parent_is_rejected_without_target_writes(self):
        parent, target = self.root/'operations', self.root/'redirected'
        parent.mkdir()
        target.mkdir()
        self.directory_alias(parent/'GNSS', target)
        with self.assertRaises(ValueError):
            reserve_operation(parent/'GNSS'/'ZED-F9P'/'2026'/'12', '1'*32, UTC, trusted_root=parent)
        self.assertEqual(list(target.iterdir()), [])
