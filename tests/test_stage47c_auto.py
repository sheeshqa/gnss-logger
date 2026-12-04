"""Worker-only policy and durable epoch accounting regression tests."""
from threading import Event
from unittest.mock import patch
import unittest

import test_stage47b_auto as baseline
from gnss_logger.conversion.auto_ledger import AutoLedger
from gnss_logger.conversion.worker import AutoWorkerError, SegmentWorker


class Stage47cTests(unittest.TestCase):
    fixture = baseline.AutoTests.fixture
    worker = baseline.AutoTests.worker

    def committed_segment(self, directory, source, status='SUCCESS', epochs=3):
        import json
        from gnss_logger.session import file_fingerprint
        output = directory/(source['artifact_id']+'.obs')
        output.write_bytes(b'committed synthetic OBS')
        segment = dict(status=status, errors=[], source=dict(rawx_epochs=4,
            sha256=source['sha256'], bytes=source['bytes']),
            validation=dict(obs=dict(epochs=epochs)), published_outputs=dict(obs=str(output)),
            output_fingerprints=dict(obs=file_fingerprint(output)),
            result_path=str(output.with_suffix('.json')))
        receipt = dict(segment, schema_id='gnss_logger.conversion.result', schema_version=1,
            identity=dict(source_sha256=source['sha256'], source_bytes=source['bytes'],
                allow_obs_without_nav=True), missing_outputs=['nav'])
        output.with_suffix('.json').write_text(json.dumps(receipt))
        return segment

    def test_publication_requires_all_commit_evidence(self):
        from gnss_logger.conversion.epoch_accounting import from_report
        segment = dict(source=dict(rawx_epochs=8), validation=dict(obs=dict(epochs=7)),
            published_outputs=dict(obs='out.obs'),
            output_fingerprints=dict(obs=dict(bytes=10, sha256='a'*64)), result_path='receipt.json')
        self.assertIsNone(from_report(dict(status='SUCCESS', segments=[segment]))['published_obs_epochs'])
        for key in ('published_outputs', 'output_fingerprints', 'result_path'):
            partial = {k: v for k, v in segment.items() if k != key}
            self.assertIn(from_report(dict(status='SUCCESS', segments=[partial]))['published_obs_epochs'], (None, 0))

    def test_receipt_file_status_and_count_validation(self):
        from gnss_logger.conversion.epoch_accounting import from_report
        path, rows = self.fixture()
        segment = self.committed_segment(path.parent, rows[0], epochs=7)
        report = dict(status='SUCCESS', segments=[segment])
        self.assertEqual(from_report(report)['published_obs_epochs'], 7)
        report['status'] = 'CANCELLED'
        self.assertEqual(from_report(report)['published_obs_epochs'], 0)
        report['status'] = 'SUCCESS'
        from pathlib import Path
        Path(segment['published_outputs']['obs']).write_bytes(b'tampered')
        errors = []
        self.assertIsNone(from_report(report, errors=errors)['published_obs_epochs'])
        self.assertTrue(errors)
        for value in (True, -1, 1.5, 2**53, '7'):
            segment['source']['rawx_epochs'] = value
            self.assertIsNone(from_report(report)['rawx_epochs'])

    def test_bad_claim_is_terminal_unknown_and_error_visible(self):
        path, rows = self.fixture()
        def execute(*args, **kwargs):
            segment = self.committed_segment(path.parent, rows[0])
            segment['output_fingerprints']['obs']['sha256'] = '0'*64
            segment['source']['rawx_epochs'] = -1
            return dict(status='SUCCESS', segments=[segment])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        worker.submit(rows[0])
        summary = worker.finish()
        self.assertIn('Auto epoch evidence invalid', summary['last_error'])
        stats = summary['ledger_stats']
        self.assertEqual(stats['artifacts'], 1)
        self.assertEqual(stats['epoch_evidence_artifacts']['published_obs_epochs'], 0)
        self.assertEqual(stats['epoch_evidence_artifacts']['rawx_epochs'], 0)
        ledger = AutoLedger(path)
        self.assertEqual(ledger.stats(), stats)
        ledger.close()

    def test_strict_operation_settings_with_applied_reset_identity(self):
        import json
        from pathlib import Path
        from types import SimpleNamespace
        from gnss_logger.conversion.results import identity
        from gnss_logger.conversion.epoch_accounting import from_report
        path, rows = self.fixture()
        segment = self.committed_segment(path.parent, rows[0], status='OBS_ONLY_INCOMPLETE_NAVIGATION')
        segment['args'] = ['converter', '-r', 'ubx']
        segment['reset_policy'] = dict(applied=True, policy='auto-reset-only/v1', evidence={
            name: 'fixture' for name in ('run_id', 'attempt_id', 'artifact_id', 'connection_id',
                'journal_id', 'source_start', 'source_end', 'rawx_gps_epoch_sha256')})
        converter = dict(sha256='f'*64)
        report = dict(status=segment['status'], segments=[segment], converter=converter,
            settings=dict(interval_s=1, allow_obs_without_nav=False))
        receipt = Path(segment['result_path'])
        value = json.loads(receipt.read_text())
        value['identity'] = identity(SimpleNamespace(interval_s=1, allow_obs_without_nav=True), segment, converter)
        receipt.write_text(json.dumps(value))
        self.assertEqual(from_report(report)['published_obs_epochs'], 3)

    def test_commit_followed_by_ledger_write_failure_is_visible(self):
        path, rows = self.fixture()
        def execute(*args, **kwargs):
            return dict(status='SUCCESS', segments=[self.committed_segment(path.parent, rows[0])])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        original = worker._ledger.append
        def append(*args, **kwargs):
            if args[1] == 'completed':
                raise OSError('ledger publication failed after commit')
            return original(*args, **kwargs)
        with patch.object(worker._ledger, 'append', append):
            worker.submit(rows[0])
            with self.assertRaises(AutoWorkerError) as caught:
                worker.finish()
        self.assertIn('ledger publication failed', caught.exception.summary['background_error'])
        self.assertEqual(caught.exception.summary['ledger_counts']['completed'], 0)

    def test_publication_verification_does_not_hold_worker_lock(self):
        from gnss_logger.conversion import epoch_accounting
        path, rows = self.fixture()
        entered, release = Event(), Event()
        original = epoch_accounting.existing
        def existing(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(*args, **kwargs)
        def execute(*args, **kwargs):
            return dict(status='SUCCESS', segments=[self.committed_segment(path.parent, rows[0])])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        with patch.object(epoch_accounting, 'existing', existing):
            try:
                worker.submit(rows[0])
                self.assertTrue(entered.wait(5))
                self.assertTrue(worker.snapshot()['active'])
                self.assertTrue(worker.cancel_current())
            finally:
                release.set()
                worker.finish()

    def test_strict_settings_and_immutable_policy(self):
        from gnss_logger.conversion.config import load
        settings = load(None)
        from dataclasses import replace
        settings = replace(settings, allow_obs_without_nav=True)
        worker = self.worker(settings=settings)
        self.assertFalse(worker.settings.allow_obs_without_nav)
        self.assertTrue(settings.allow_obs_without_nav)
        with self.assertRaises(AttributeError):
            worker.auto_reset_obs_without_nav = True
        worker.finish()

    def test_opt_in_request_flag_only_when_true(self):
        from gnss_logger.conversion.service import ConversionRequest
        calls = []
        def request(**kwargs):
            calls.append(kwargs)
            return ConversionRequest(config=kwargs['config'])
        with patch('gnss_logger.conversion.worker.ConversionRequest', request):
            self.worker().finish()
            self.worker(auto_reset_obs_without_nav=True).finish()
        self.assertNotIn('auto_reset_obs_without_nav', calls[0])
        self.assertIs(calls[1]['auto_reset_obs_without_nav'], True)

    def test_converter_exception_is_terminal(self):
        path, rows = self.fixture()
        def execute(*args, **kwargs):
            raise RuntimeError('fake converter failure')
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        worker.submit(rows[0])
        summary = worker.finish()
        self.assertEqual(summary['ledger_stats']['outcomes'], {'FAILED': 1})
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        self.assertEqual(worker.resume_deferred()['admitted'], 0)
        worker.finish()

    def test_cancel_does_not_claim_publication(self):
        path, rows = self.fixture()
        entered = Event()
        def execute(request, sources, cancel):
            entered.set()
            self.assertTrue(cancel.wait(5))
            return dict(status='CANCELLED', errors=[], segments=[dict(errors=[],
                source=dict(rawx_epochs=8), validation=dict(obs=dict(epochs=7)))])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        worker.submit(rows[0])
        self.assertTrue(entered.wait(5))
        self.assertTrue(worker.cancel_current())
        stats = worker.finish()['ledger_stats']
        self.assertEqual(stats['outcomes'], {'CANCELLED': 1})
        self.assertEqual(stats['epochs']['published_obs_epochs'], 0)
    def test_policy_validation(self):
        for value in (0, 1, None, 'true'):
            with self.assertRaises(ValueError):
                SegmentWorker(auto_reset_obs_without_nav=value)

    def test_latest_evidence_reopen_and_old_events(self):
        path, rows = self.fixture()
        artifact = {k: rows[0][k] for k in AutoLedger.KEYS}
        evidence = dict(rawx_epochs=8, validated_obs_epochs=7, published_obs_epochs=7)
        ledger = AutoLedger(path)
        ledger.append(artifact, 'processing')
        ledger.append(artifact, 'completed', 'OBS_ONLY_INCOMPLETE_NAVIGATION', epoch_evidence=evidence)
        ledger.append(artifact, 'completed', 'OBS_ONLY_INCOMPLETE_NAVIGATION', epoch_evidence=evidence)
        expected = ledger.stats()
        self.assertEqual(expected['epochs'], evidence)
        self.assertEqual(expected['outcomes'], {'OBS_ONLY_INCOMPLETE_NAVIGATION': 1})
        ledger.close()
        ledger = AutoLedger(path)
        self.assertEqual(ledger.stats(), expected)
        with patch.object(ledger, 'events', side_effect=AssertionError('snapshot scanned ledger')):
            self.assertEqual(ledger.stats(), expected)
        ledger.close()

    def test_interrupted_evidence_recovery_does_not_double_count(self):
        path, rows = self.fixture()
        artifact = {k: rows[0][k] for k in AutoLedger.KEYS}
        ledger = AutoLedger(path)
        ledger.append(artifact, 'processing', epoch_evidence=dict(
            rawx_epochs=8, validated_obs_epochs=None, published_obs_epochs=None))
        ledger.close()
        def execute(request, sources, cancel):
            self.assertEqual(sources[0].sha256, artifact['sha256'])
            self.assertEqual(sources[0].size, artifact['bytes'])
            return dict(status='FAILED', errors=[], segments=[dict(errors=[],
                source=dict(rawx_epochs=8), validation=dict(obs=dict(epochs=6)))])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        self.assertEqual(worker.snapshot()['ledger_stats']['epochs']['rawx_epochs'], 8)
        self.assertEqual(worker.resume_deferred()['admitted'], 1)
        stats = worker.finish()['ledger_stats']
        self.assertEqual(stats['artifacts'], 1)
        self.assertEqual(stats['epochs'], dict(rawx_epochs=8,
            validated_obs_epochs=6, published_obs_epochs=0))

    def test_old_schema_unknown_evidence_and_strict_extension(self):
        import json
        path, rows = self.fixture()
        ledger = AutoLedger(path)
        ledger.append({k: rows[0][k] for k in AutoLedger.KEYS}, 'completed', 'FAILED')
        ledger.close()
        original = path.read_text()
        self.assertNotIn('epoch_evidence', json.loads(original))
        ledger = AutoLedger(path)
        self.assertEqual(ledger.stats()['epoch_evidence_artifacts']['rawx_epochs'], 0)
        ledger.close()
        row = json.loads(original)
        row['unknown'] = 1
        path.write_text(json.dumps(row)+'\n')
        with self.assertRaises(ValueError):
            AutoLedger(path)

    def test_counts_are_safe_integers(self):
        path, rows = self.fixture()
        ledger = AutoLedger(path)
        self.addCleanup(ledger.close)
        artifact = {k: rows[0][k] for k in AutoLedger.KEYS}
        for value in (-1, True, 1.5, 2**53):
            with self.assertRaises(ValueError):
                ledger.append(artifact, 'completed', 'SUCCESS', epoch_evidence=dict(
                    rawx_epochs=value, validated_obs_epochs=None, published_obs_epochs=None))

    def test_validation_is_not_publication_and_failed_is_terminal(self):
        path, rows = self.fixture()
        def execute(*args, **kwargs):
            return dict(status='FAILED', errors=[], segments=[dict(errors=[],
                source=dict(rawx_epochs=12), validation=dict(obs=dict(epochs=11)))])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        worker.submit(rows[0])
        summary = worker.finish()
        self.assertEqual(summary['ledger_stats']['epochs'], dict(
            rawx_epochs=12, validated_obs_epochs=11, published_obs_epochs=0))
        recovered = self.worker(execute_call=execute)
        recovered.configure_ledger(path)
        self.assertEqual(recovered.resume_deferred()['admitted'], 0)
        recovered.finish()

    def test_obs_only_survives_later_success(self):
        path, rows = self.fixture()
        calls = []
        def execute(*args, **kwargs):
            calls.append(1)
            status = 'OBS_ONLY_INCOMPLETE_NAVIGATION' if len(calls) == 1 else 'SUCCESS'
            return dict(status=status, errors=[], segments=[self.committed_segment(
                path.parent, rows[len(calls)-1], status=status)])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        worker.submit(rows[0])
        worker.submit(rows[1])
        summary = worker.finish()
        self.assertTrue(summary['obs_only_incomplete'])
        self.assertEqual(summary['ledger_stats']['epochs']['published_obs_epochs'], 6)
        recovered = self.worker(execute_call=execute)
        recovered.configure_ledger(path)
        self.assertTrue(recovered.snapshot()['obs_only_incomplete'])
        self.assertEqual(recovered.resume_deferred()['admitted'], 0)
        self.assertEqual(recovered.finish()['ledger_stats'], summary['ledger_stats'])
