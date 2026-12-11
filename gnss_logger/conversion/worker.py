"""Optional sequential conversion of committed recording artifacts."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread

from .service import ConversionRequest, execute
from .selection import Source
from .auto_ledger import AutoLedger
from .epoch_accounting import from_report

# Legacy patched executors can have the original three-argument signature.
_SERVICE_EXECUTE = execute


class AutoWorkerError(RuntimeError):
    """Auto failed after draining; summary can be attached to a recording report."""

    def __init__(self, summary):
        super().__init__('Auto ledger/recovery failed')
        self.summary = summary


class SegmentWorker:
    def __init__(self, config=None, receiver_model=None, capacity=32, *, settings=None, execute_call=None,
                 auto_reset_obs_without_nav: bool = False):
        from dataclasses import replace
        if type(auto_reset_obs_without_nav) is not bool:
            raise ValueError('auto_reset_obs_without_nav must be boolean')
        self._auto_reset_obs_without_nav = auto_reset_obs_without_nav
        self.settings = replace(settings, allow_obs_without_nav=False) if settings is not None else None
        self.request = ConversionRequest(config=config, **(
            {'auto_reset_obs_without_nav': True} if auto_reset_obs_without_nav else {}))
        self.args = self.request
        self.receiver_model = receiver_model
        self._execute_call = execute_call
        if type(capacity) is not int or capacity < 1:
            raise ValueError('capacity must be positive')
        self.queue = Queue(maxsize=capacity)
        self._ledger = None
        self._validator = None
        self._resume_limit = None
        self._resume_lock = Lock()
        self._ledger_error = None
        self._pending_ids = set()
        self.closed = Event()
        self.enabled = Event()
        self.enabled.set()
        self._lock = Lock()
        self._current_cancel = None
        self.counts = Counter()
        self.deferred = 0
        self.last_report = None
        self.last_error = None
        self.thread = Thread(target=self._run, name='gnss-convbin')
        self.thread.start()

    @property
    def auto_reset_obs_without_nav(self):
        return self._auto_reset_obs_without_nav

    def configure_ledger(self, path, *, validator=None):
        """Opt in before the first submit; same path is idempotent.

        validator(artifact, ledger_path) may impose additional parent authority.
        Ledger errors propagate on admission; background errors make finish fail.
        """
        with self._lock:
            if self._ledger is not None:
                if Path(path).absolute() != self._ledger.path:
                    raise ValueError('Worker already bound to another ledger')
                return
            if self.closed.is_set() or self._pending_ids or self.counts or self.deferred:
                raise ValueError('Configure ledger before admission')
            ledger = AutoLedger(path)
            self._ledger = ledger
            from dataclasses import replace
            self.request = replace(self.request, auto_recovery_directory=ledger.directory,
                                   runs_root=ledger.directory.parent.parent.parent)
            self.args = self.request
            self._validator = validator

    def _verify(self, artifact, *, check_content=True):
        self._ledger.verify(artifact, check_content=check_content)
        if check_content and self._validator is not None:
            self._validator(dict(artifact), self._ledger.path)

    def request_resume(self, limit=32):
        """Cheap UI signal; disk scan runs on the conversion worker thread."""
        self._check_limit(limit)
        if (self.closed.is_set() or self._ledger is None or not self.enabled.is_set()
                or self._ledger_error is not None):
            return False
        with self._resume_lock:
            self._resume_limit = limit
        return True

    def _check_limit(self, limit):
        if type(limit) is not int or not 1 <= limit <= self.queue.maxsize:
            raise ValueError('Resume limit must be within queue capacity')

    def resume_deferred(self, limit=32):
        """Explicitly recover deferred, disabled and crash-interrupted entries."""
        self._check_limit(limit)
        with self._lock:
            if self._ledger is None:
                raise ValueError('No ledger configured')
            ledger = self._ledger
            end = ledger.path.stat().st_size
            if not self.enabled.is_set() or self.closed.is_set():
                return dict(admitted=0, queued=self.queue.qsize(), ledger_path=str(ledger.path))
        admitted = 0
        # Scan a committed prefix: concurrent admissions may append after end.
        # Neither the disk index nor content hashing holds the admission lock.
        for row in ledger.current(end):
            artifact = row['artifact']
            with self._lock:
                if admitted >= limit or self.queue.full() or self.closed.is_set() or not self.enabled.is_set():
                    break
                if row['state'] == 'completed' or artifact['artifact_id'] in self._pending_ids:
                    continue
            self._verify(artifact)
            with self._lock:
                if self.closed.is_set() or not self.enabled.is_set() or self.queue.full():
                    break
                latest = ledger.latest(artifact['artifact_id'])
                if latest is None or latest['state'] == 'completed' or artifact['artifact_id'] in self._pending_ids:
                    continue
                if latest['artifact'] != artifact:
                    raise ValueError('Conflicting auto artifact identity')
                if self._submit(artifact, recovery=True):
                    admitted += 1
        return dict(admitted=admitted, queued=self.queue.qsize(), ledger_path=str(ledger.path))

    def submit(self, artifact):
        with self._lock:
            if self.closed.is_set():
                return False
            if self._ledger_error is not None:
                raise RuntimeError('Auto ledger failed') from self._ledger_error
            if self._ledger is not None:
                artifact = {k: artifact[k] for k in AutoLedger.KEYS}
                self._verify(artifact, check_content=False)
                prior = self._ledger.latest(artifact['artifact_id'])
                if prior is not None:
                    if prior['artifact'] != artifact:
                        raise ValueError('Conflicting auto artifact identity')
                    return False
                if not self.enabled.is_set():
                    self._ledger.append(artifact, 'disabled')
                    return False
            elif self.closed.is_set() or not self.enabled.is_set():
                return False
            return self._submit(artifact)

    def set_enabled(self, enabled):
        """Control admission only; queued and current work finish normally."""
        with self._lock:
            self.enabled.set() if enabled else self.enabled.clear()

    def record_admission_failure(self, error):
        """Parent callback refused admission: expose failure without claiming durability.

        Stop admission until an explicit user enable; already queued work keeps
        its existing Off/Cancel semantics. No artifact ID is retained here.
        """
        with self._lock:
            self.counts['ADMISSION_FAILED'] += 1
            self.last_error = str(error)[:2048]
            self.enabled.clear()

    def cancel_current(self):
        with self._lock:
            if self._current_cancel is not None:
                self._current_cancel.set()
                return True
            return False

    def snapshot(self):
        """Detached bounded auto-queue state; no percentage or CLI parsing."""
        with self._lock:
            return deepcopy(dict(enabled=self.enabled.is_set(), closed=self.closed.is_set(),
                active=self._current_cancel is not None, queued=self.queue.qsize(),
                statuses=dict(self.counts), deferred=self.deferred,
                last_report=self.last_report, last_error=self.last_error,
                ledger_path=str(self._ledger.path) if self._ledger else None,
                ledger_counts=self._ledger.counts() if self._ledger else None,
                ledger_stats=self._ledger.stats() if self._ledger else None,
                policy=dict(auto_reset_obs_without_nav=self.auto_reset_obs_without_nav,
                            allow_obs_without_nav=False),
                obs_only_incomplete=any((self._ledger.stats()['outcomes'] if self._ledger
                    else self.counts).get(status, 0) for status in
                    ('OBS_ONLY', 'OBS_ONLY_INCOMPLETE_NAVIGATION')),
                background_error=str(self._ledger_error)[:2048] if self._ledger_error is not None else None))

    def _submit(self, artifact, recovery=False):
        source = Source(Path(artifact['path']), run_id=artifact['run_id'],
                        attempt_id=artifact['attempt_id'], artifact_id=artifact['artifact_id'],
                        size=artifact['bytes'], sha256=artifact['sha256'],
                        utc_day=artifact['utc_day'], receiver_model=self.receiver_model)
        if self._ledger is not None:
            if self.queue.full():
                if not recovery:
                    self._ledger.append(artifact, 'deferred')
                    self.deferred += 1
                return False
            self._ledger.append(artifact, 'accepted')
        try:
            self._pending_ids.add(source.artifact_id)
            self.queue.put_nowait(source)
            return True
        except Full:
            self._pending_ids.discard(source.artifact_id)
            self.deferred += 1
            return False

    def _run(self):
        while True:
            with self._resume_lock:
                limit, self._resume_limit = self._resume_limit, None
            if limit is not None:
                try:
                    self.resume_deferred(limit)
                except Exception as error:
                    with self._lock:
                        self._ledger_error = error
                        self.enabled.clear()
                        self.counts['BACKGROUND_FAILED'] += 1
                        self.last_error = str(error)[:2048]
            try:
                source = self.queue.get(timeout=0.25)
            except Empty:
                if self.closed.is_set():
                    return
                continue
            conversion_started = False
            try:
                execution_request = self.request
                with self._lock:
                    self._current_cancel = Event()
                    if self._ledger is not None:
                        artifact = dict(path=str(source.path), run_id=source.run_id,
                            attempt_id=source.attempt_id, artifact_id=source.artifact_id,
                            bytes=source.size, sha256=source.sha256, utc_day=source.utc_day)
                if self._ledger is not None:
                    # Hash and parent validation never hold the admission/UI lock.
                    self._verify(artifact)
                    with self._lock:
                        history_end = self._ledger.path.stat().st_size
                    # Admission can append while this committed prefix is scanned.
                    # Never hold the UI/admission lock during an unbounded disk scan.
                    prior_processing = any(row['artifact']['artifact_id'] == source.artifact_id
                        and row['state'] == 'processing' for row in self._ledger.events(history_end))
                    with self._lock:
                        from dataclasses import replace
                        execution_request = replace(self.request,
                            auto_recovery_require_ticket=prior_processing)
                        self._ledger.append(artifact, 'processing')
                effective_settings = self.settings
                if effective_settings is None and self._execute_call is None and execute is _SERVICE_EXECUTE:
                    from dataclasses import replace
                    from .config import load
                    effective_settings = replace(load(self.request.config), allow_obs_without_nav=False)
                conversion_started = True
                report = (self._execute_call or execute)(execution_request, sources=[source], cancel=self._current_cancel,
                                 **({'settings': effective_settings} if effective_settings is not None else {}))
                if report.get('auto_recovery', {}).get('blocked'):
                    conversion_started = False
                    raise ValueError('Auto recovery blocked: '+'; '.join(report.get('errors', [])))
                accounting_errors = []
                evidence = from_report(report, source=source, errors=accounting_errors)
                errors = report.get('errors', []) + (report['segments'][0].get('errors', [])
                    if report.get('segments') else []) + accounting_errors
                conversion_started = False
                with self._lock:
                    if self._ledger is not None:
                        self._ledger.append(artifact, 'completed', report['status'], epoch_evidence=evidence)
                    self.counts[report['status']] += 1
                    self.last_report = report.get('report_path')
                    if errors:
                        self.last_error = errors[-1]
            except Exception as error:
                with self._lock:
                    if self._ledger is not None:
                        if conversion_started:
                            try:
                                self._ledger.append(artifact, 'completed', 'FAILED')
                            except Exception as ledger_error:
                                self._ledger_error = ledger_error
                                self.enabled.clear()
                        else:
                            self._ledger_error = error
                            self.enabled.clear()
                    self.counts['FAILED'] += 1
                    self.last_error = str(error)[:2048]
            finally:
                with self._lock:
                    self._current_cancel = None
                    self._pending_ids.discard(source.artifact_id)

    def finish(self):
        with self._lock:
            self.closed.set()
        self.thread.join()
        try:
            result = self.snapshot()
        finally:
            if self._ledger is not None:
                self._ledger.close()
        if self._ledger_error is not None:
            raise AutoWorkerError(result) from self._ledger_error
        return result
