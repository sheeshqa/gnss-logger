"""Synthetic publication crash/restart tests; no native converter or receiver.

Hard termination intentionally bypasses Python rollback. These tests establish
process-crash behavior, not power-loss durability or native converter behavior.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from unittest import TestCase
from unittest.mock import patch

import test_stage31_conversion as fixtures
from gnss_logger.conversion import engine, results
from gnss_logger.conversion.config import load
from gnss_logger.conversion.selection import Source
from gnss_logger.session import file_fingerprint


def _context(root):
    settings = load(root/'conversion.toml')
    source = Source(root/'segment one.ubx')
    destination = root/'rinex'
    destination.mkdir(exist_ok=True)
    converter = dict(options=['-hr'], **file_fingerprint(settings.executable))
    report = engine.stage_report(settings, source, destination, converter['options'])
    return settings, source, converter, report


def _synthetic_invoke(args, cwd, timeout, **kwargs):
    (Path(cwd)/'output.obs').write_text(fixtures.obs_text(), encoding='ascii')
    (Path(cwd)/'output.nav').write_text(fixtures.nav_text(), encoding='ascii')
    return dict(returncode=0, timed_out=False, stdout='', stderr='')


def _child(root, boundary):
    settings, source, converter, report = _context(root)
    original = results.publish_exclusive
    def publish(staged, target):
        original(staged, target)
        reached = (boundary == 'first-output' and Path(target).suffix == '.obs'
                   or boundary == 'receipt' and str(target).endswith('.conversion.json'))
        if reached:
            # Directory is the ready barrier, created only after the PID closes.
            (root/'barrier.pid').write_text(str(os.getpid()), encoding='ascii')
            (root/'barrier.ready').mkdir()
            while True:
                time.sleep(.05)
    with patch.object(results, 'publish_exclusive', publish):
        engine.convert(settings, source, report, False, converter,
                       invoke_call=_synthetic_invoke)
    (root/'restart.json').write_text(json.dumps(report), encoding='utf-8')


class PublicationCrashTests(TestCase):
    setUp = fixtures.ConversionTests.setUp

    def _bytes(self):
        return {p.relative_to(self.output).as_posix(): p.read_bytes()
                for p in self.output.iterdir() if p.is_file()}

    def _launch(self, mode):
        # The base executable owns the interpreter PID on Windows, unlike the
        # GUIvenv redirector. Only the parent test runner uses GUIvenv.
        executable = sys._base_executable
        env = os.environ.copy()
        env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
        return subprocess.Popen([executable, str(Path(__file__).resolve()),
                                 str(self.root), mode], env=env,
                                cwd=Path(__file__).resolve().parents[1],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def _crash(self, boundary):
        child = self._launch(boundary)
        try:
            deadline = time.monotonic()+15
            while not (self.root/'barrier.ready').is_dir():
                if child.poll() is not None:
                    self.fail(repr(child.communicate(timeout=3)))
                self.assertLess(time.monotonic(), deadline, 'publication barrier timed out')
                time.sleep(.01)
            self.assertEqual(int((self.root/'barrier.pid').read_text()), child.pid)
            self.assertIsNone(child.poll())
            child.kill()  # Scoped to this exact Popen handle; no process-tree kill.
            self.assertNotEqual(child.wait(timeout=5), 0)
            self.assertIsNotNone(child.poll())
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            child.communicate(timeout=3)

    def _restart(self):
        child = self._launch('restart')
        try:
            stdout, stderr = child.communicate(timeout=15)
            self.assertEqual(child.returncode, 0, (stdout, stderr))
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            child.communicate(timeout=3)
        return json.loads((self.root/'restart.json').read_text(encoding='utf-8'))

    def test_crash_after_first_output_restart_conflicts_without_overwrite(self):
        self.output.mkdir()
        (self.output/'prior.obs').write_bytes(b'prior committed bytes')
        self._crash('first-output')
        saved = self._bytes()
        self.assertEqual(len([p for p in saved if p.endswith('.obs')]), 2)
        self.assertFalse(any(p.endswith('.conversion.json') for p in saved))
        self.assertFalse(any(p.endswith('.nav') for p in saved))
        report = self._restart()
        self.assertEqual(report['status'], 'CONFLICT')
        self.assertEqual(report['published_outputs'], {})
        self.assertEqual(self._bytes(), saved)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_crash_after_receipt_restart_verifies_reuse_without_duplicates(self):
        self.output.mkdir()
        (self.output/'prior.obs').write_bytes(b'prior committed bytes')
        self._crash('receipt')
        saved = self._bytes()
        self.assertEqual(len(saved), 4)  # prior, OBS, NAV, receipt
        for _ in range(2):
            report = self._restart()
            self.assertEqual(report['status'], 'ALREADY_CONVERTED')
            self.assertEqual(set(report['published_outputs']), {'obs', 'nav'})
            self.assertEqual(self._bytes(), saved)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_cancel_before_spawn_never_starts_process(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(engine.subprocess, 'Popen') as spawn:
            with self.assertRaises(KeyboardInterrupt):
                engine.invoke(['unused'], self.root, 1, cancel)
        spawn.assert_not_called()
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_cancel_at_snapshot_precommit_and_during_commit(self):
        for boundary in ('snapshot', 'precommit', 'duringcommit'):
            with self.subTest(boundary=boundary):
                # Separate destinations retain every previous iteration's bytes.
                settings, source, converter, report = _context(self.root)
                destination = self.output/boundary
                destination.mkdir()
                (destination/'prior.obs').write_bytes(b'prior committed bytes')
                report = engine.stage_report(settings, source, destination, converter['options'])
                cancel = threading.Event()
                calls = []
                original_snapshot = engine.snapshot
                original_navigation = engine.navigation
                original_publish = results.publish_exclusive
                def snapshot(*args):
                    cancel.set()  # Request while snapshot operation is active.
                    return original_snapshot(*args)
                def navigation(*args):
                    value = original_navigation(*args)
                    cancel.set()
                    return value
                def publish(*args):
                    original_publish(*args)
                    cancel.set()
                def invoke(*args, **kwargs):
                    calls.append(args)
                    return _synthetic_invoke(*args, **kwargs)
                target, name, replacement = {
                    'snapshot': (engine, 'snapshot', snapshot),
                    'precommit': (engine, 'navigation', navigation),
                    'duringcommit': (results, 'publish_exclusive', publish),
                }[boundary]
                with patch.object(target, name, replacement):
                    if boundary == 'duringcommit':
                        engine.convert(settings, source, report, False, converter,
                                       cancel, invoke_call=invoke)
                    else:
                        with self.assertRaises(KeyboardInterrupt):
                            engine.convert(settings, source, report, False, converter,
                                           cancel, invoke_call=invoke)
                self.assertTrue(cancel.is_set())
                self.assertEqual((destination/'prior.obs').read_bytes(), b'prior committed bytes')
                self.assertEqual(self.source.read_bytes(), self.original)
                self.assertFalse(list(destination.glob('.convbin-*')))
                if boundary == 'duringcommit':
                    saved = {p.name: p.read_bytes() for p in destination.iterdir()}
                    restart = engine.stage_report(settings, source, destination, converter['options'])
                    engine.convert(settings, source, restart, False, converter,
                                   invoke_call=lambda *a, **k: self.fail('reuse invoked converter'))
                    self.assertEqual(restart['status'], 'ALREADY_CONVERTED')
                    self.assertEqual(saved, {p.name: p.read_bytes() for p in destination.iterdir()})
                else:
                    self.assertEqual([p.name for p in destination.iterdir()], ['prior.obs'])
                    self.assertEqual(len(calls), int(boundary == 'precommit'))


if __name__ == '__main__':
    _child(Path(sys.argv[1]), sys.argv[2])
