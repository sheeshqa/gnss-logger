"""Offline source-admission regressions; no native converter or receiver."""
import os
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

import test_stage31_conversion as fixtures
import test_stage47g_conversion as layout_fixtures
from gnss_logger.conversion.service import ConversionRequest, execute
from gnss_logger.conversion.selection import Source
from gnss_logger.conversion.config import load
from gnss_logger.recording.layout import read_layout


class ArchiveEligibilityTests(unittest.TestCase):
    setUp = fixtures.ConversionTests.setUp
    invoke = layout_fixtures.HumanConversionTests.invoke
    record_owned = layout_fixtures.HumanConversionTests.record_owned

    def active_archive(self):
        controller=self.record_owned()
        manifest=controller.directory/'manifest.json'
        manifest.rename(controller.directory/'terminal.fixture.json')
        layout=read_layout(controller.directory/'layout.json')
        segment=next(a for a in layout['artifacts'] if a['role']=='DAILY')
        return controller,Path(segment['path'])

    def test_closed_live_neighbor_is_allowed(self):
        controller,path=self.active_archive()
        report=execute(ConversionRequest(config=self.config,input=path),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],0,report)
        self.assertEqual(report['source_eligibility'][0]['basis'],'CLOSED_COMPLETE')

    def test_unknown_neighbor_is_refused_before_any_invoke(self):
        controller,path=self.active_archive()
        unknown=path.parent/'unregistered.ubx'
        unknown.write_bytes(self.original)
        report=execute(ConversionRequest(config=self.config,input=unknown),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])
        self.assertIn(str(unknown),[r['path'] for r in report['unsafe_inputs']])

    def test_mixed_directory_reports_part_and_unknown_without_partial_conversion(self):
        controller,path=self.active_archive()
        part=path.parent/'growing.ubx.part'; part.write_bytes(self.original)
        unknown=path.parent/'unknown.ubx'; unknown.write_bytes(self.original)
        report=execute(ConversionRequest(config=self.config,input=path.parent),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])
        self.assertTrue({str(part),str(unknown)} <= {r['path'] for r in report['unsafe_inputs']})
        self.assertFalse(list(self.output.rglob('*.obs')))

    def test_external_alias_of_recording_file_is_refused(self):
        controller,path=self.active_archive()
        alias=self.root/'external-hardlink.ubx'; os.link(path,alias)
        report=execute(ConversionRequest(config=self.config,input=alias),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])

    def test_external_source_mutated_between_selection_and_snapshot_is_refused(self):
        from gnss_logger.conversion import engine
        original=engine.snapshot
        def mutate(source,target):
            source.path.write_bytes(source.path.read_bytes()+self.original)
            return original(source,target)
        with patch.object(engine,'snapshot',side_effect=mutate):
            report=execute(ConversionRequest(config=self.config,input=self.source),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])

    def test_primary_of_active_attempt_is_refused(self):
        controller,path=self.active_archive()
        layout=read_layout(controller.directory/'layout.json')
        primary=Path(next(a['path'] for a in layout['artifacts'] if a['role']=='PRIMARY'))
        report=execute(ConversionRequest(config=self.config,input=primary),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])

    def test_custom_active_payload_root_is_protected_before_descriptor(self):
        payload=self.root/'custom'; payload.mkdir()
        path=payload/'active.ubx'; path.write_bytes(self.original)
        report=execute(ConversionRequest(config=self.config,input=path,protected_roots=(payload,)),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])

    def test_old_closed_primary_and_repeat_keep_source_and_outputs(self):
        controller=self.record_owned()
        layout=read_layout(controller.directory/'layout.json')
        primary=Path(next(a['path'] for a in layout['artifacts'] if a['role']=='PRIMARY'))
        original=primary.read_bytes()
        reports=[execute(ConversionRequest(config=self.config,input=primary),invoke_call=self.invoke) for _ in range(2)]
        self.assertTrue(all(r['exit_code']==0 for r in reports),reports)
        self.assertNotEqual(reports[0]['output_directory'],reports[1]['output_directory'])
        self.assertEqual(primary.read_bytes(),original)

    def test_alternate_metadata_root_grants_only_its_registered_file(self):
        controller,path=self.active_archive()
        settings=replace(load(self.config),runs_root=self.root/'empty-metadata')
        report=execute(ConversionRequest(input=path,recording_roots=(self.root/'internal/runs',)),
                       settings=settings,invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],0,report)
        self.assertEqual(report['source_eligibility'][0]['basis'],'CLOSED_COMPLETE')

    def test_bad_context_types_are_rejected(self):
        for value in (None,[],['C:/runs'],('C:/runs',),(Path('relative'),)):
            with self.subTest(value=value),self.assertRaises(ValueError):
                ConversionRequest(recording_roots=value)

    def test_replacement_with_identical_bytes_is_rejected(self):
        from gnss_logger.conversion import engine
        original=engine.snapshot
        def substitute(source,target):
            replacement=self.root/'replacement.fixture'
            replacement.write_bytes(source.path.read_bytes())
            os.replace(replacement,source.path)
            return original(source,target)
        with patch.object(engine,'snapshot',side_effect=substitute):
            report=execute(ConversionRequest(config=self.config,input=self.source),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])

    def test_live_callback_can_convert_closed_segment_before_terminal_manifest(self):
        reports=[]
        def closed(artifact):
            directory=self.root/'internal/runs'/artifact['run_id']/'attempts'/artifact['attempt_id']
            self.assertFalse((directory/'manifest.json').exists())
            reports.append(execute(ConversionRequest(config=self.config,input=Path(artifact['path'])),invoke_call=self.invoke))
        controller=self.record_owned(closed)
        self.assertTrue(reports)
        self.assertTrue(all(r['exit_code']==0 for r in reports),reports)
        self.assertTrue(all(r['source_eligibility'][0]['basis']=='CLOSED_COMPLETE' for r in reports))
        self.assertEqual(controller.received,controller.journal.written)

    def test_junction_directory_is_rejected_before_selection(self):
        alias=self.root/'junction'
        if os.name=='nt':
            created=subprocess.run(['cmd','/c','mklink','/J',str(alias),str(self.source.parent)],
                                   capture_output=True)
            self.assertEqual(created.returncode,0,created.stderr)
        else:
            alias.symlink_to(self.source.parent,target_is_directory=True)
        report=execute(ConversionRequest(config=self.config,input=alias),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])

    def test_persisted_user_root_protects_cli_before_layout_exists(self):
        controller,path=self.active_archive()
        (controller.directory/'layout.json').rename(controller.directory/'layout.fixture')
        unknown=path.parent/'pre-layout.ubx'; unknown.write_bytes(self.original)
        report=execute(ConversionRequest(config=self.config,input=unknown),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertIn(str(unknown),[r['path'] for r in report['unsafe_inputs']])
        self.assertEqual(self.calls,[])

    def test_two_parallel_operations_keep_source_and_separate_outputs(self):
        original=self.source.read_bytes()
        request=ConversionRequest(config=self.config,input=self.source,human_names=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            reports=list(pool.map(lambda _:execute(request,invoke_call=self.invoke),range(2)))
        self.assertTrue(all(r['exit_code']==0 for r in reports),reports)
        self.assertNotEqual(reports[0]['output_directory'],reports[1]['output_directory'])
        self.assertEqual(self.source.read_bytes(),original)
        self.assertEqual(len(list(self.output.rglob('*.obs'))),2)

    def test_directory_growth_after_admission_aborts_before_invoke(self):
        from gnss_logger.conversion import service
        original=service.reserve_operation
        def grow(*args,**kwargs):
            directory=original(*args,**kwargs)
            (self.root/'late.ubx').write_bytes(self.original)
            return directory
        with patch.object(service,'reserve_operation',side_effect=grow):
            report=execute(ConversionRequest(config=self.config,input=self.root,human_names=True),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],1,report)
        self.assertEqual(self.calls,[])
        self.assertIn(str(self.root/'late.ubx'),[r['path'] for r in report['unsafe_inputs']])

    def test_terminal_publication_between_authority_read_and_classification(self):
        from gnss_logger.conversion import eligibility
        controller,path=self.active_archive()
        original=eligibility._read
        def publish_after_read(metadata):
            value=original(metadata)
            if metadata==controller.directory/'manifest.start.json':
                terminal=controller.directory/'manifest.json'
                if not terminal.exists():
                    terminal.write_bytes((controller.directory/'terminal.fixture.json').read_bytes())
            return value
        with patch.object(eligibility,'_read',side_effect=publish_after_read):
            report=execute(ConversionRequest(config=self.config,input=path),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],0,report)

    def test_quality_exit_does_not_make_verified_closed_primary_unsafe(self):
        controller=self.record_owned()
        metadata=controller.directory/'manifest.json'
        manifest=json.loads(metadata.read_text())
        manifest['exit_code']=3
        metadata.write_text(json.dumps(manifest))
        primary=Path(next(a['path'] for a in manifest['artifacts'] if a['kind']=='PRIMARY'))
        report=execute(ConversionRequest(config=self.config,input=primary),invoke_call=self.invoke)
        self.assertEqual(report['exit_code'],0,report)
        authority=report['source_eligibility'][0]['authority']
        self.assertEqual(authority['recording_exit_code'],3)
        self.assertEqual(authority['run_id'],controller.run_id)
        self.assertEqual(authority['recording_integrity'],'VERIFIED')
