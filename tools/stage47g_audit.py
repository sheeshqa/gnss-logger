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
    result = dict(schema_id='stage47g.audit', schema_version=1,
                  created_utc=datetime.now(timezone.utc).isoformat(),
                  protected_count=len(current),
                  protected_unchanged=current == before == expected,
                  regression=regression,
                  source_snapshot_match=load(directory/'regression-source-snapshot.json') == snapshot(),
                  acceptance_complete=False, open_findings=['G-02'])
    result['verification_passed'] = (len(current) == 93 and result['protected_unchanged']
                                     and result['source_snapshot_match'] and regression['passed'])
    write(directory/'protected-after.json', current)
    write(directory/'summary.json', result)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['verification_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
