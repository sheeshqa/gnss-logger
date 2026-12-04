"""Read-back verification of Stage 4.7c evidence; no receiver/converter launch."""
import argparse
from datetime import datetime, timezone
from pathlib import Path

from stage47a_evidence import REPO, fingerprint, load, write
from stage47a_regression import snapshot


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('native', 'regression', 'gui', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=False)
    native = load(args.native / 'summary.json')
    regression = load(args.regression / 'regression-final.json')
    gui = load(args.gui / 'aggregate.json')
    before = load(args.native / 'inventory-before.json')
    after = load(args.native / 'inventory-after.json')
    protected = []
    for row in before:
        path = row['path']
        protected.append(dict(path=path, current=fingerprint(path)))
    # Inventory schema is inspected rather than inferred from filenames.
    unchanged = before == after and all(
        current['current'] == row['actual'] for current, row in zip(protected, before))
    source_match = snapshot() == load(args.regression / 'regression-source-snapshot.json')
    trace = load(args.native / 'process-trace.json')
    children = [child for call in trace for child in call['children']]
    conversions = [call for call in trace if call['args'][-1] == 'input.ubx']
    gui_rows = gui['results']
    passed = bool(native['passed'] and regression['passed'] and gui['passed']
        and unchanged and source_match and not regression['failures'] and not regression['errors']
        and not regression['expected_failures'] and not regression['unexpected_successes']
        and len(regression['skips']) == 1
        and 'test_supplied_log_regression' in regression['skips'][0]['test']
        and len(conversions) == 6 and all(call['children'] for call in trace)
        and all(c['reaped'] for c in children)
        and all(child['returncode'] == 0 for call in conversions for child in call['children'])
        and len(gui_rows) == 6 and all(row['mode'] == 'source' and row['passed'] for row in gui_rows))
    summary = dict(passed=passed, created_utc=datetime.now(timezone.utc).isoformat(),
        repository=str(REPO), source_matches_regression=source_match,
        protected_inputs_unchanged=unchanged, protected_inputs=len(protected),
        native_children=len(children), native_children_reaped=all(c['reaped'] for c in children),
        native_conversion_calls=len(conversions),
        regression=regression, source_gui_cases=len(gui_rows),
        native_summary=str(args.native / 'summary.json'),
        gui_aggregate=str(args.gui / 'aggregate.json'))
    write(args.output / 'protected-input-recheck.json', protected)
    write(args.output / 'summary.json', summary)
    print(summary)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
