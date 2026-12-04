"""Recording lifecycle adapters; the existing controller owns all recording I/O."""
from copy import deepcopy
from dataclasses import replace
from threading import Event, Lock, Thread

from ..recording.controller import RecordController
from ..conversion.worker import SegmentWorker
from ..session import write_new_json
from .auto_resume import validate_auto_artifact


# Keep protocol/type dispatch independent of the injectable worker factory.
# Tests and adapters may replace SegmentWorker with a custom callable.
_SEGMENT_WORKER_TYPE = SegmentWorker


def _configure_layout_worker(settings, worker):
    """Use readable conversion names for new-layout recordings, not legacy jobs.

    Admission has not begun yet: the controller callback is attached below.
    Custom worker protocols without a conversion request remain supported.
    """
    if getattr(settings, 'user_root', None) is not None and isinstance(worker, _SEGMENT_WORKER_TYPE):
        worker.request = replace(worker.request, human_names=True, runs_root=settings.output)
        worker.args = worker.request


def run_recording(settings, *, controller=None, stop=None, convert_config=None,
                  conversion_settings=None, worker=None, runner=None,
                  auto_reset_obs_without_nav=False):
    """Blocking structured service. runner is an optional external CLI boundary."""
    if type(auto_reset_obs_without_nav) is not bool:
        raise ValueError('auto_reset_obs_without_nav must be boolean')
    if auto_reset_obs_without_nav and worker is None and convert_config is None and conversion_settings is None:
        raise ValueError('Auto reset OBS policy requires automatic conversion configuration')
    controller = controller if controller is not None else RecordController()
    if (convert_config is not None or conversion_settings is not None or worker is not None) and settings.daily_root is None:
        raise ValueError('Automatic conversion requires daily_root')
    if worker is None and (convert_config is not None or conversion_settings is not None):
        worker = SegmentWorker(convert_config, receiver_model=settings.binding.model,
                               settings=conversion_settings,
                               **({'auto_reset_obs_without_nav': True} if auto_reset_obs_without_nav else {}))
    elif auto_reset_obs_without_nav and not (
            isinstance(worker, _SEGMENT_WORKER_TYPE) and worker.auto_reset_obs_without_nav):
        raise ValueError('Supplied worker must explicitly enable the Auto reset OBS policy')
    if worker is not None:
        _configure_layout_worker(settings, worker)
        if isinstance(worker, _SEGMENT_WORKER_TYPE):
            def submit(artifact):
                try:
                    worker.configure_ledger(controller.directory / 'auto-ledger.jsonl',
                                            validator=validate_auto_artifact)
                    return worker.submit(artifact)
                except (OSError, ValueError, KeyError, RuntimeError) as error:
                    worker.record_admission_failure(str(error))
                    return False
            controller.on_segment = submit
        else:
            controller.on_segment = worker.submit
    try:
        report = controller.run(settings, stop) if runner is None else runner(controller,settings)[1]
    finally:
        if worker is not None:
            try:
                conversion = worker.finish()
            except (OSError, ValueError, RuntimeError) as error:
                # Auto failure must not discard an already finalized recording
                # report. Never hide a still-running owner or custom protocol
                # failure: only the joined built-in worker has this contract.
                if not isinstance(worker, _SEGMENT_WORKER_TYPE) or worker.thread.is_alive():
                    raise
                conversion = worker.snapshot()
                conversion['statuses']['AUTO_FAILED'] = conversion['statuses'].get('AUTO_FAILED', 0) + 1
                conversion['last_error'] = str(error.__cause__ or error)[:2048]
                conversion['finalization_error'] = str(error)[:2048]
    if worker is not None:
        report['extensions']['gnss_logger.conversion'] = conversion
        if controller.directory is not None:
            summary = controller.directory/'conversion-summary.json'
            try:
                write_new_json(summary, conversion)
            except OSError as error:
                conversion['summary_error'] = str(error)
            else:
                conversion['summary_path'] = str(summary.resolve())
    return report


class RecordingHandle:
    """Single-use asynchronous owner. Stop is a request; result marks completion."""
    def __init__(self, settings, *, controller=None, convert_config=None, conversion_settings=None, worker_factory=None,
                 auto_reset_obs_without_nav=False):
        if type(auto_reset_obs_without_nav) is not bool:
            raise ValueError('auto_reset_obs_without_nav must be boolean')
        if auto_reset_obs_without_nav and convert_config is None and conversion_settings is None:
            raise ValueError('Auto reset OBS policy requires automatic conversion configuration')
        if (convert_config is not None or conversion_settings is not None) and settings.daily_root is None:
            raise ValueError('Automatic conversion requires daily_root')
        self.settings = settings
        self.controller = controller if controller is not None else RecordController()
        self.convert_config = convert_config
        self.conversion_settings = conversion_settings
        self.auto_reset_obs_without_nav = auto_reset_obs_without_nav
        self._worker_factory = worker_factory
        self._stop = Event()
        self._done = Event()
        self._lock = Lock()
        self._thread = None
        self._worker = None
        self._auto_enabled = True
        self._report = None
        self._error = None

    @property
    def operation_id(self):
        return self.controller.run_id

    def start(self):
        with self._lock:
            if self._thread is not None:
                raise RuntimeError('RecordingHandle has already started')
            self._thread = Thread(target=self._run, name='gnss-recording')
            try:
                self._thread.start()
            except Exception as error:
                self._error = error
                self._done.set()
                raise
        return self

    def stop(self):
        self._stop.set()
        self.controller.request_stop('stop_requested')

    def set_auto_conversion(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('enabled must be boolean')
        with self._lock:
            self._auto_enabled = enabled
            if self._worker is not None:
                self._worker.set_enabled(enabled)

    def cancel_conversion(self):
        with self._lock:
            if self._worker is not None:
                return self._worker.cancel_current()
            return False

    def request_auto_resume(self):
        """Cheap signal only; the conversion worker scans durable work off UI."""
        with self._lock:
            if self._worker is not None and not self._done.is_set():
                request = getattr(self._worker, 'request_resume', None)
                if request is not None:
                    return request()
        return False

    def _run(self):
        try:
            with self._lock:
                if self.convert_config is not None or self.conversion_settings is not None:
                    self._worker = (self._worker_factory or SegmentWorker)(self.convert_config, receiver_model=self.settings.binding.model,
                        settings=self.conversion_settings,
                        **({'auto_reset_obs_without_nav': True} if self.auto_reset_obs_without_nav else {}))
                    self._worker.set_enabled(self._auto_enabled)
            report = run_recording(self.settings, controller=self.controller,
                                   stop=self._stop, worker=self._worker)
            with self._lock:
                self._report = deepcopy(report)
        except BaseException as error:
            with self._lock:
                self._error = error
        finally:
            self._done.set()

    def snapshot(self):
        recording = self.controller.snapshot()
        with self._lock:
            error = str(self._error) if self._error is not None else None
            worker = self._worker
        phase = recording['extensions']['gnss_logger.recording']['monitor_phase']
        lifecycle = ('FAILED' if error else 'FINISHED') if self._done.is_set() else phase
        if not self._done.is_set() and phase == 'FINISHED':
            lifecycle = 'FINALIZING'  # automatic conversions/summary still draining
        return dict(operation_id=self.controller.run_id, operation_type='recording',
                    lifecycle=lifecycle, stop_requested=self._stop.is_set(),
                    recording=recording, error=error,
                    auto_conversion=worker.snapshot() if worker is not None else None)

    def result(self, wait=False, timeout=None):
        if wait:
            self._done.wait(timeout)
        if not self._done.is_set():
            return None
        with self._lock:
            error, report = self._error, self._report
        if error is not None:
            raise error
        return deepcopy(report)

    def shutdown(self, wait=False, timeout=None):
        self.stop()
        with self._lock:
            if self._thread is None:
                return None  # nothing was opened; no worker can signal completion
        return self.result(wait=wait, timeout=timeout)


def start_recording(settings, **options):
    return RecordingHandle(settings, **options).start()
