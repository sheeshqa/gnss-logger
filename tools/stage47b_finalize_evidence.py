"""Join final Stage4.7b evidence and recheck protected originals; no hardware."""
import argparse
import contextlib
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest

from stage47a_evidence import REPO, fingerprint, inputs, inventory, load, write
from stage47a_regression import snapshot


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('replay', 'regression', 'native', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    replay = load(args.replay / 'summary.json')
    regression = load(args.regression / 'regression-final.json')
    native = load(args.native / 'aggregate.json')
    before_code = snapshot()
    sys.path[:0] = [str(REPO), str(REPO / 'tests')]
    with (output / 'acceptance-targets.txt').open('x', encoding='utf-8') as stream, \
            contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        suite = unittest.defaultTestLoader.discover(str(REPO / 'tests'),
            pattern='stage47a_acceptance_targets.py')
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    targets = dict(tests=result.testsRun, failures=len(result.failures),
        errors=len(result.errors), skipped=len(result.skipped), passed=result.wasSuccessful())
    write(output / 'acceptance-targets.json', targets)
    _, expected = inputs(REPO.parents[1])
    current_inputs = inventory(expected)
    write(output / 'inventory-after.json', current_inputs)
    inputs_match = current_inputs == load(args.replay / 'inventory-before.json')
    code_match = before_code == snapshot() == load(args.regression / 'regression-source-snapshot.json')
    skips = regression.get('skips', [])
    known_skip_only = (len(skips) == 1 and 'test_supplied_log_regression' in skips[0]['test']
        and skips[0]['reason'] == 'User log is local and is not distributed with the repository')
    matrix = native.get('results', [])
    native_match = (len(matrix) == 6 and all(item.get('passed')
        and item['acceptance']['device_pixel_ratio'] == float(item['scale'])
        and item['acceptance']['serial_open_calls'] == 0
        and item['acceptance']['subprocess_calls'] == 0
        and item['acceptance']['shutdown_complete_all_four'] for item in matrix))
    checks = dict(replay_passed=replay['passed'], protected_inputs_unchanged=inputs_match,
        source_matches_final_regression=code_match, regression_passed=regression['passed'],
        known_skip_only=known_skip_only, native_matrix_passed=native_match,
        targets_passed=targets['passed'] and targets['tests'] == 3 and not targets['skipped'])
    summary = dict(passed=all(checks.values()), checks=checks,
        created_utc=datetime.now(timezone.utc).isoformat(), protected_inputs=len(current_inputs),
        regression=regression, targets=targets,
        replay=str(args.replay.resolve()), native=str(args.native.resolve()),
        replay_scope='Direct production Projection, not RecordController or native convbin',
        native_scope='Source mock GUI, not hardware or frozen build',
        tools={str(path.relative_to(REPO)): fingerprint(path) for path in
            (Path(__file__), REPO / 'tools/stage47b_replay.py', REPO / 'tools/stage47a_regression.py')})
    write(output / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
