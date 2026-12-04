"""Durable auto accounting with synthetic recorder data and fake conversion."""
import json
import hashlib
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

from gnss_logger.recording.schema import validate_record
from gnss_logger.conversion.auto_ledger import AutoLedger
from gnss_logger.conversion.worker import AutoWorkerError, SegmentWorker


class AutoTests(unittest.TestCase):
    def fixture(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)/('a'*32)/'attempts'/('b'*32)
        (directory/'artifacts').mkdir(parents=True)
        rows = []
        for index in range(4):
            identifier = f'{index:032x}'
            source = directory/(identifier+'.ubx')
            data = b'closed UBX fixture '+bytes([index])
            source.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            row = dict(schema_id='gnss_logger.stage2.artifact', schema_version=2,
                contract_version='stage2.3/v2', run_id='a'*32, attempt_id='b'*32,
                connection_id='c'*32, journal_id='d'*32, artifact_id=identifier,
                path=str(source), final_path=str(source), kind='UNDATED', utc_day=None,
                generation=0, state='CLOSED_COMPLETE', bytes=len(data), synced_bytes=len(data),
                sha256=digest, synced_sha256=digest, error=None, first_rawx_utc=None,
                last_rawx_utc=None, source_start=0, source_end=len(data), partial_day=True,
                close_reason='STOP')
            validate_record(row)
            (directory/'artifacts'/(identifier+'.json')).write_text(json.dumps(row))
            rows.append(row)
        return directory/'auto-ledger.jsonl', rows

    def worker(self, **kwargs):
        worker = SegmentWorker(**kwargs)
        self.addCleanup(lambda: worker.finish() if not worker.closed.is_set() else None)
        return worker

    def test_overflow_disabled_dedupe_and_new_worker_resume(self):
        path, rows = self.fixture()
        entered, release = Event(), Event()
        calls = []
        def execute(request, sources, cancel):
            calls.append(sources[0].artifact_id)
            entered.set()
            self.assertTrue(release.wait(5))
            return dict(status='SUCCESS', errors=[], segments=[])
        worker = self.worker(capacity=1, execute_call=execute)
        worker.configure_ledger(path)
        worker.configure_ledger(path)
        try:
            self.assertTrue(worker.submit(rows[0]))
            self.assertTrue(entered.wait(5))
            self.assertTrue(worker.submit(rows[1]))
            self.assertFalse(worker.submit(rows[2]))
            self.assertFalse(worker.submit(rows[2]))
            self.assertEqual(worker.snapshot()['ledger_counts']['deferred'], 1)
            worker.set_enabled(False)
            # Use a distinct closed artifact from this recording.
            if len(rows) > 3:
                self.assertFalse(worker.submit(rows[3]))
            worker.set_enabled(True)
            self.assertEqual(len(calls), 1)
        finally:
            release.set()
            summary = worker.finish()
        self.assertEqual(summary['deferred'], 1)
        self.assertEqual(summary['ledger_counts']['deferred'], 1)
        recovered = self.worker(capacity=1, execute_call=execute)
        recovered.configure_ledger(path)
        self.assertEqual(recovered.resume_deferred(limit=1)['admitted'], 1)
        recovered.finish()
        self.assertEqual(calls.count(rows[2]['artifact_id']), 1)

    def test_exclusive_lock_validator_and_tamper(self):
        path, rows = self.fixture()
        worker = self.worker()
        seen = []
        worker.configure_ledger(path, validator=lambda a, p: seen.append((a['artifact_id'], p)))
        other = self.worker()
        with self.assertRaises(OSError):
            other.configure_ledger(path)
        worker.set_enabled(False)
        self.assertFalse(worker.request_resume())
        self.assertFalse(worker.submit(rows[0]))
        self.assertEqual(seen, [])  # Parent content validator runs off admission.
        worker.finish()
        Path(rows[0]['path']).write_bytes(b'tampered')
        recovered = self.worker()
        recovered.configure_ledger(path)
        with self.assertRaises(ValueError):
            recovered.resume_deferred()
        self.assertEqual(recovered.snapshot()['queued'], 0)
        recovered.finish()

    def test_malformed_and_wrong_owner(self):
        path, rows = self.fixture()
        ledger = AutoLedger(path)
        artifact = {k: rows[0][k] for k in AutoLedger.KEYS}
        ledger.append(artifact, 'deferred')
        ledger.close()
        text = path.read_text()
        path.write_text(text.replace(artifact['run_id'], '0'*32))
        with self.assertRaises(ValueError):
            AutoLedger(path)
        path.write_text(text+'{')
        with self.assertRaises(ValueError):
            AutoLedger(path)

    def test_legacy_and_limits(self):
        worker = self.worker(capacity=1, execute_call=lambda *a, **k: dict(status='SUCCESS', errors=[], segments=[]))
        with self.assertRaises(ValueError):
            worker.resume_deferred(limit=2)
        worker.set_enabled(False)
        self.assertFalse(worker.submit({}))
        worker.record_admission_failure('x'*5000)
        snapshot = worker.snapshot()
        self.assertFalse(snapshot['enabled'])
        self.assertEqual(snapshot['statuses']['ADMISSION_FAILED'], 1)
        self.assertEqual(len(snapshot['last_error']), 2048)
        self.assertEqual(worker.finish()['deferred'], 0)

    def test_interrupted_processing_requires_explicit_resume(self):
        path, rows = self.fixture()
        artifact = {k: rows[0][k] for k in AutoLedger.KEYS}
        ledger = AutoLedger(path)
        ledger.append(artifact, 'accepted')
        ledger.append(artifact, 'processing')
        ledger.close()
        calls = []
        def execute(*args, **kwargs):
            calls.append(kwargs['sources'][0].artifact_id)
            return dict(status='SUCCESS', errors=[], segments=[])
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path)
        worker.set_enabled(False)
        self.assertEqual(worker.resume_deferred()['admitted'], 0)
        worker.set_enabled(True)
        self.assertEqual(calls, [])
        self.assertEqual(worker.resume_deferred()['admitted'], 1)
        self.assertEqual(worker.finish()['ledger_counts']['completed'], 1)
        self.assertEqual(calls, [artifact['artifact_id']])

    def test_hash_and_recovery_scan_do_not_block_admission_or_ui(self):
        path, rows = self.fixture()
        for mode in ('execute_hash', 'resume_hash', 'resume_scan'):
            with self.subTest(mode=mode):
                if path.exists():
                    path.unlink()
                worker = self.worker(execute_call=lambda *a, **k: dict(status='SUCCESS', errors=[], segments=[]))
                worker.configure_ledger(path)
                ledger = worker._ledger
                entered, release, responsive = Event(), Event(), Event()
                errors = []
                original_verify, original_current = ledger.verify, ledger.current
                def verify(artifact, *, check_content=True):
                    if check_content and artifact['artifact_id'] == rows[0]['artifact_id']:
                        entered.set()
                        if not release.wait(5):
                            raise TimeoutError('hash gate')
                    return original_verify(artifact, check_content=check_content)
                def current(end=None):
                    entered.set()
                    if not release.wait(5):
                        raise TimeoutError('scan gate')
                    yield from original_current(end)
                def ui_and_recorder():
                    try:
                        worker.snapshot()
                        worker.submit(rows[1])
                        worker.cancel_current()
                        worker.request_resume(limit=1)
                    except Exception as error:
                        errors.append(error)
                    finally:
                        responsive.set()
                if mode != 'execute_hash':
                    worker.set_enabled(False)
                    worker.submit(rows[0])
                    worker.set_enabled(True)
                method = 'current' if mode == 'resume_scan' else 'verify'
                replacement = current if mode == 'resume_scan' else verify
                ui_thread = None
                with patch.object(ledger, method, replacement):
                    try:
                        if mode == 'execute_hash':
                            worker.submit(rows[0])
                        else:
                            self.assertTrue(worker.request_resume(limit=1))
                        self.assertTrue(entered.wait(5))
                        ui_thread = Thread(target=ui_and_recorder)
                        ui_thread.start()
                        self.assertTrue(responsive.wait(1), 'UI/admission waited for hash or scan')
                        self.assertEqual(errors, [])
                    finally:
                        release.set()
                        if ui_thread is not None:
                            ui_thread.join(5)
                        worker.finish()

    def test_background_failure_disables_admission_and_finish_releases_ownership(self):
        path, rows = self.fixture()
        calls = []
        def execute(*args, **kwargs):
            calls.append(kwargs)
            return dict(status='SUCCESS', errors=[], segments=[])
        def reject(*args):
            raise ValueError('closed authority rejected')
        worker = self.worker(execute_call=execute)
        worker.configure_ledger(path, validator=reject)
        self.assertTrue(worker.submit(rows[0]))
        with self.assertRaises(AutoWorkerError) as caught:
            worker.finish()
        summary = caught.exception.summary
        self.assertTrue(worker.closed.is_set())
        self.assertFalse(worker.thread.is_alive())
        self.assertFalse(summary['enabled'])
        self.assertEqual(summary['statuses']['FAILED'], 1)
        self.assertEqual(summary['background_error'], 'closed authority rejected')
        self.assertEqual(summary['ledger_counts']['completed'], 0)
        self.assertFalse(worker.request_resume())
        self.assertEqual(calls, [])
        recovered = AutoLedger(path)
        self.assertEqual(recovered.counts()['accepted'], 1)
        recovered.close()


if __name__ == '__main__':
    unittest.main()
