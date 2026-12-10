"""Stage47a synthetic evidence only; importing this module starts no work.

All payloads belong to a fresh child directory of the caller's root. No serial
reader or installed converter is used. Callers must serialize process probes
with the repository's full suite. Results contain JSON values only.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch
import json
import struct
import subprocess
import sys
import tempfile
import time

from gnss_logger.device.ubx import UBXParser, packet
from gnss_logger.mock import synthetic_epoch, synthetic_nav
from gnss_logger.recording.time_policy import TimeResolver

START = datetime(2026, 10, 28, 12, tzinfo=timezone.utc)


def raw(stamp=START, flags=1, leap=18, week=None):
    body = bytearray(synthetic_epoch(stamp)[6:-2])
    body[10], body[12] = leap & 255, flags
    if week is not None:
        struct.pack_into('<H', body, 8, week)
    return UBXParser().feed(packet(2, 0x15, body))[0]


def probe_time():
    def sequence(stamps, arrivals, **options):
        resolver = TimeResolver()
        decisions = []
        for index, (stamp, arrival) in enumerate(zip(stamps, arrivals)):
            frame = raw(stamp, **(options if index == len(stamps)-1 else {}))
            decision = resolver.update(frame, int(arrival * 1e9))
            decisions.append(dict(decision=decision, snapshot=resolver.snapshot()))
        return decisions
    stamps = [START + timedelta(seconds=i) for i in range(3)]
    stale = TimeResolver()
    stale.update(raw(), 0)
    stale.update(raw(stamps[1]), 10**9)
    stale_decision = stale.update(UBXParser().feed(synthetic_nav())[0], 6010753500)
    midnight = datetime(2026, 10, 28, 23, 59, 58, tzinfo=timezone.utc)
    week_boundary = datetime(2026, 10, 31, 23, 59, 41, tzinfo=timezone.utc)
    return dict(control=sequence(stamps, [0, 1, 2]),
                delayed=sequence(stamps, [0, 1, 4.6078336]),
                stale_sfrbx=dict(decision=stale_decision, snapshot=stale.snapshot()),
                reset=sequence(stamps, [0, 1, 2], flags=3),
                leap=sequence(stamps, [0, 1, 2], leap=19),
                invalid_week=sequence(stamps, [0, 1, 2], week=0),
                gps_week=sequence([week_boundary + timedelta(seconds=i) for i in range(2)], [0, 1]),
                midnight=sequence([midnight + timedelta(seconds=i) for i in range(4)], [0, 1, 2, 3]))


def probe_projection(root):
    from test_stage2_record import Clock, ScriptReader, USB, identity
    from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
    from gnss_logger.recording.controller import RecordController
    from gnss_logger.recording.projection import Projection
    from gnss_logger.recording.verification import Verifier
    from gnss_logger.session import file_fingerprint
    result = {}
    for hz in (1, .001):
        directory = Path(root) / ('expected1' if hz == 1 else 'expected0001')
        clock, readers = Clock(), []
        steps = [(0, identity())] + [(i+1, synthetic_epoch(START+timedelta(seconds=i))) for i in range(72)]
        def reader(settings, connection):
            value = ScriptReader(connection, steps, clock)
            readers.append(value)
            return value
        settings = RecordSettings(directory/'runs', 'COM_TEST',
            DeviceBinding('ZED-F9P', USB['vid'], USB['pid'], usb_location=USB['usb_location']),
            1000, daily_root=directory/'data', expected_hz=hz)
        # Isolate time segmentation from the independent default capacity-four
        # verifier overflow. Still perform real read-back for every artifact.
        def projection(*args):
            return Projection(*args, verifier_factory=lambda: Verifier(capacity=128))
        controller = RecordController(reader_factory=reader, clock=clock,
            sync_interval=.01, identity_timeout=1000, projection_factory=projection)
        report = controller.run(settings)
        artifacts = [json.loads(p.read_text(encoding='utf-8'))
                     for p in controller.projection.artifact_directory.glob('*.json')
                     if '.open.' not in p.name and '.failed.' not in p.name]
        primary = Path(controller.artifacts[0]['path'])
        rawx_counts = {a['artifact_id']: sum(frame[:2] == (2, 0x15)
            for frame in UBXParser().feed(Path(a['path']).read_bytes())) for a in artifacts}
        result[str(hz)] = dict(generation=controller.projection.time.generation,
            segments=sum(count > 0 for count in rawx_counts.values()),
            rawx_counts=rawx_counts, rawx_epochs=sum(rawx_counts.values()),
            total_segments=len(artifacts), kinds=[a['kind'] for a in artifacts],
            received=report['accounting']['received'], unarchived=report['accounting']['unarchived'],
            primary_exact=primary.read_bytes() == readers[0].returned,
            primary=file_fingerprint(primary), artifacts=artifacts)
    return result


def probe_auto(root):
    from gnss_logger.conversion.worker import SegmentWorker
    entered, release = Event(), Event()
    processed, tokens = [], []
    def execute(request, sources, *, cancel):
        tokens.append(cancel)
        if not processed:
            entered.set()
            if not release.wait(10):
                raise TimeoutError('Auto fixture gate not released')
        processed.append(sources[0].artifact_id)
        return dict(status='INTERRUPTED' if cancel.is_set() else 'SUCCESS', errors=[], segments=[])
    def artifact(index):
        return dict(path=str(Path(root)/'synthetic.ubx'), run_id='a'*32,
                    attempt_id='b'*32, artifact_id=f'{index:032x}', bytes=0,
                    sha256='0'*64, utc_day='2026-10-28')
    worker = SegmentWorker(capacity=32, execute_call=execute)
    try:
        accepted = [artifact(0)['artifact_id']]
        if not worker.submit(artifact(0)) or not entered.wait(5):
            raise RuntimeError('Auto did not reach active barrier')
        for index in range(1, 33):
            if not worker.submit(artifact(index)):
                raise AssertionError('Queue filled before capacity')
            accepted.append(artifact(index)['artifact_id'])
        rejected = artifact(33)['artifact_id']
        overflow_return = worker.submit(artifact(33))
        full = worker.snapshot()
        worker.set_enabled(False)
        off_return = worker.submit(artifact(34))
        off = worker.snapshot()
        off_cancelled = tokens[0].is_set()
        cancelled = worker.cancel_current()
        after_cancel = worker.snapshot()
        token_cancelled = tokens[0].is_set()
    finally:
        release.set()
        summary = worker.finish()
    return dict(full=full, overflow_return=overflow_return, off_return=off_return,
        off=off, off_cancelled=off_cancelled, cancel_return=cancelled,
        after_cancel=after_cancel, token_cancelled=token_cancelled,
        accepted_ids=accepted, processed_ids=processed, rejected_id=rejected,
        summary=summary, thread_alive=worker.thread.is_alive(),
        durable_deferred_ids=summary.get('deferred_ids', []),
        durable_id_fields=[key for key in summary if 'id' in key])


def probe_missing_nav(root):
    from dataclasses import replace
    from gnss_logger.gui.conversions import MockConversionBackend
    from gnss_logger.conversion.service import ConversionRequest
    backend = MockConversionBackend(Path(root))
    source = backend.make_fixture('obs_only')
    settings = backend.load_settings()
    reports = {}
    for allow in (False, True):
        report = backend.execute(ConversionRequest(input=source, allow_obs_without_nav=allow),
                                 settings=replace(settings, allow_obs_without_nav=False))
        segment = report['segments'][0]
        reports['opt_in' if allow else 'strict'] = dict(status=report['status'],
            exit_code=report['exit_code'], outputs=segment['published_outputs'],
            checks=segment.get('validation', {}), errors=segment['errors'],
            report_path=report['report_path'])
    return reports


def probe_child(root):
    """Exercise production invoke with a direct synthetic child, never convbin."""
    from gnss_logger.conversion.engine import invoke
    from gnss_logger.session import file_fingerprint
    directory = Path(root)
    directory.mkdir(parents=True, exist_ok=True)
    ready, marker = directory/'pid.json', directory/'ready'
    executable = str(Path(getattr(sys, '_base_executable', None) or sys.executable).resolve())
    executable_fingerprint = file_fingerprint(Path(executable))
    cancel, done = Event(), Event()
    trace, children, outcome = [], [], {}
    def mark(event, **values):
        trace.append(dict(event=event, utc=datetime.now(timezone.utc).isoformat(),
                          monotonic_ns=time.monotonic_ns(), **values))
    real_popen = subprocess.Popen
    def spawn(*args, **kwargs):
        child = real_popen(*args, **kwargs)
        children.append(child)
        mark('spawn', pid=child.pid)
        return child
    code = ("import os,sys,time,json; from pathlib import Path; "
            "Path(sys.argv[1]).write_text(json.dumps({'pid':os.getpid()})); "
            "Path(sys.argv[2]).mkdir(); time.sleep(60)")
    def run():
        try:
            outcome['result'] = invoke([executable, '-c', code, str(ready), str(marker)], directory, 20, cancel)
        except KeyboardInterrupt:
            outcome['interrupted'] = True
            mark('invoke_interrupted')
        except BaseException as error:
            outcome['error'] = repr(error)
        finally:
            done.set()
    with patch('gnss_logger.conversion.engine.subprocess.Popen', spawn):
        thread = Thread(target=run, name='stage47a-invoke')
        thread.start()
        try:
            deadline = time.monotonic()+8
            while not marker.is_dir():
                if done.wait(.01) or time.monotonic() >= deadline:
                    raise RuntimeError('Synthetic child never reached readiness')
            pid = json.loads(ready.read_text())['pid']
            if not children or pid != children[0].pid:
                raise AssertionError('Interpreter is not the direct Popen child')
            mark('ready', pid=pid)
            poll_before_cancel = children[0].poll()
            if poll_before_cancel is not None:
                raise AssertionError('Synthetic child exited before cancellation request')
            mark('cancel_request', pid=pid, poll_before_cancel=poll_before_cancel)
            cancel_ns = trace[-1]['monotonic_ns']
            cancel.set()
            if not done.wait(5):
                raise TimeoutError('invoke cancellation did not finish')
        finally:
            cancel.set()
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)
                mark('reaped', pid=child.pid, returncode=child.returncode)
            thread.join(timeout=5)
    finish_ns = next(item['monotonic_ns'] for item in trace if item['event'] == 'invoke_interrupted')
    return dict(executable=executable, executable_fingerprint=executable_fingerprint,
                direct_pid=pid, poll_before_cancel=poll_before_cancel,
                cancel_to_invoke_finish_s=(finish_ns-cancel_ns)/1e9, trace=trace, outcome=outcome,
                thread_alive=thread.is_alive(), reaped=all(c.poll() is not None for c in children))


def probe_gui_guard(root, *, source=None, shared_root=None):
    """Optional Qt import; call the actual window guard with inert dependencies."""
    try:
        from gnss_logger.gui.main_window import MainWindow
    except ImportError as error:
        return dict(available=False, reason=str(error))
    directory = Path(root)
    if source is None or shared_root is None:
        projection = probe_projection(directory/'verified-projection')
        source = next(a for a in projection['1']['artifacts'] if a['first_rawx_utc'] is not None)
        shared_root = directory/'verified-projection'/'expected1'/'data'
    from gnss_logger.session import file_fingerprint
    archive = Path(source['path'])
    fingerprint = file_fingerprint(archive)
    if source['state'] != 'CLOSED_COMPLETE' or fingerprint != dict(bytes=source['bytes'], sha256=source['sha256']):
        raise AssertionError('Guard fixture must be a verified CLOSED_COMPLETE artifact')
    from gnss_logger.conversion.service import ConversionRequest
    errors, starts = [], []
    settings = SimpleNamespace(output_root=directory/'rinex')
    request = ConversionRequest(input=archive)
    fake = SimpleNamespace(
        conversion=SimpleNamespace(conversion_settings=lambda: settings, conversion_request=lambda: request),
        conversion_backend=SimpleNamespace(is_mock=False),
        coordinator=SimpleNamespace(_handle=SimpleNamespace(controller=SimpleNamespace(run_id='a'*32),
            settings=SimpleNamespace(output=directory/'runs', daily_root=Path(shared_root),user_root=None)),
            view=lambda: dict(auto_capable=False)),
        conversion_coordinator=SimpleNamespace(start=lambda *args: starts.append(True) or False),
        tr=lambda text: text, _error=errors.append)
    MainWindow._run_conversion(fake)
    return dict(available=True, archive=str(archive), blocked=bool(errors),
                errors=errors, start_calls=len(starts), artifact_state=source['state'],
                artifact_id=source['artifact_id'], fingerprint_verified=True,
                shared_root=str(shared_root), active_run_id='a'*32,
                archive_run_id=source['run_id'])


def run_probes(root, *, include_child=True, include_gui=False):
    """Parent runner entry point. Own a unique payload tree and preserve evidence."""
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    payload = Path(tempfile.mkdtemp(prefix='stage47a-', dir=root))
    result = dict(schema_version=1, stage='47a', payload_root=str(payload),
                  time=probe_time(), projection=probe_projection(payload/'projection'),
                  auto=probe_auto(payload/'auto'), missing_nav=probe_missing_nav(payload/'nav'))
    if include_child:
        result['child'] = probe_child(payload/'child')
    if include_gui:
        source = next(a for a in result['projection']['1']['artifacts'] if a['first_rawx_utc'] is not None)
        result['gui_guard'] = probe_gui_guard(payload/'gui', source=source,
            shared_root=payload/'projection'/'expected1'/'data')
    json.dumps(result)  # Fail here if a probe accidentally exports runtime objects.
    return result
