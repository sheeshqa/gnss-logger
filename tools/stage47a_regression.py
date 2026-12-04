"""Run discovered baseline tests and persist their exact output in fresh files."""
import argparse
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
import unittest

from stage47a_evidence import REPO, fingerprint, write


def snapshot():
    return {str(path.relative_to(REPO)): fingerprint(path)
            for directory in ('gnss_logger', 'tests')
            for path in sorted((REPO / directory).rglob('*.py'))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    directory = args.output.resolve()
    if not directory.is_dir():
        raise ValueError('Evidence output must exist')
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    sys.path.insert(0, str(REPO))
    before = snapshot()
    started = time.monotonic()
    with (directory / 'regression-final.txt').open('x', encoding='utf-8') as stream, \
            contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        suite = unittest.defaultTestLoader.discover(str(REPO / 'tests'))
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    summary = dict(tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
        skips=[dict(test=str(test), reason=reason) for test, reason in result.skipped],
        expected_failures=len(result.expectedFailures), unexpected_successes=len(result.unexpectedSuccesses),
        elapsed_s=round(time.monotonic() - started, 3), snapshot_match=before == snapshot(),
        created_utc=datetime.now(timezone.utc).isoformat(),
        executable=sys.executable, python=sys.version, qt_platform='offscreen')
    summary['passed'] = result.wasSuccessful() and summary['snapshot_match']
    write(directory / 'regression-final.json', summary)
    write(directory / 'regression-source-snapshot.json', before)
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
