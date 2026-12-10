"""Exclusive before/after audit for Stage4.7e, never modifies protected inputs."""
import argparse
import json
from pathlib import Path
from stage47a_evidence import fingerprint, write, REPO

ROOT=REPO.parents[1]
BASELINE=ROOT/'reports/stage47d-final-20261210-01/inventory-final.json'


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=('before','after'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    directory=args.output.resolve()
    expected=load(BASELINE)
    current={p:fingerprint(Path(p)) for p in expected}
    if args.phase=='before':
        directory.mkdir(parents=True,exist_ok=False)
        write(directory/'protected-before.json',current)
        if current!=expected or len(current)!=93:
            raise ValueError('Protected input inventory no longer matches Stage4.7d')
        print('Protected93 verified before regression',flush=True)
        return
    before=load(directory/'protected-before.json')
    regression=load(directory/'regression-final.json')
    snapshot=load(directory/'regression-source-snapshot.json')
    match=all(fingerprint(REPO/p)==v for p,v in snapshot.items())
    summary=dict(schema_id='stage47e.final',schema_version=1,
        protected_count=len(current),protected_unchanged=current==before==expected,
        regression=regression,regression_source_match_now=match,
        production_scope='Archive admission only; receiver/profile/convbin and scientific data unchanged')
    summary['passed']=summary['protected_unchanged'] and match and regression['passed']
    write(directory/'protected-after.json',current)
    write(directory/'summary.json',summary)
    print(json.dumps(summary),flush=True)
    if not summary['passed']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
