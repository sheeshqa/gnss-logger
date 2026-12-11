"""Read-only protected input audit; persist new Stage47g evidence exclusively."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from stage47a_evidence import fingerprint, write
from stage47a_regression import snapshot
from stage47e_evidence import BASELINE, load


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    directory = args.output.resolve()
    expected = load(BASELINE)
    before = load(directory/'protected-before.json')
    current = {path: fingerprint(Path(path)) for path in expected}
    regression = load(directory/'regression-final.json')
    regression_log = (directory/'regression-final.txt').read_text(encoding='utf-8')
    g02_test = 'test_live_auto_retries_transient_windows_manifest_access_denial'
    g02_passed = any(line.endswith(' ... ok') and g02_test in line
                     for line in regression_log.splitlines())
    result = dict(schema_id='stage47g.audit', schema_version=1,
                  created_utc=datetime.now(timezone.utc).isoformat(),
                  protected_count=len(current),
                  protected_unchanged=current == before == expected,
                  regression=regression,
                  source_snapshot_match=load(directory/'regression-source-snapshot.json') == snapshot(),
                  g02_fault_injection_test_passed=g02_passed)
    result['verification_passed'] = (len(current) == 93 and result['protected_unchanged']
                                     and result['source_snapshot_match'] and regression['passed']
                                     and g02_passed)
    result['acceptance_complete'] = result['verification_passed']
    result['open_findings'] = [] if result['acceptance_complete'] else ['G-02']
    write(directory/'protected-after-final.json', current)
    write(directory/'summary-final.json', result)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['acceptance_complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
