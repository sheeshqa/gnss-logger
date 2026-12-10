"""Read back isolated results and preserve a final non-production audit summary."""
from collections import Counter
from pathlib import Path
import stage47d_alternate as a

ROOT=a.e.ROOT
SLOTS=ROOT/'reports/stage47d-alt-slots-20261210-01'
REGRESSION=ROOT/'reports/stage47d-regression-20261210-01'
OUT=ROOT/'reports/stage47d-final-20261210-01'
REPO=Path(__file__).resolve().parents[1]


def main():
    OUT.mkdir(exist_ok=False)
    protected=a.e.load(a.OLD/'inventory-after.json')
    current={p:a.e.fingerprint(p) for p in protected}
    regression=a.e.load(REGRESSION/'regression-final.json')
    snapshot=a.e.load(REGRESSION/'regression-source-snapshot.json')
    source_match=all(a.e.fingerprint(REPO/p)==v for p,v in snapshot.items())
    comparisons=[]
    for receiver in ('X20P','F9P'):
        for name,base in [('baseline',a.OLD),('mask_none_304',a.FOLLOW),('rinex_304',a.OLD)]:
            old,ra,ca=a.observation_records(base/receiver/name/'output.obs')
            new,rb,cb=a.observation_records(a.OUT/receiver/name/'output.obs')
            common={s:set(old['codes'].get(s,[]))&set(new['codes'].get(s,[])) for s in 'GRE'}
            counts=Counter(); examples=[]; epochs=set(); transitions=Counter()
            for k in sorted(ra.keys()|rb.keys()):
                if k[1][0] not in common or k[2] not in common[k[1][0]]:
                    continue
                left=ra.get(k); right=rb.get(k)
                if left==right:
                    continue
                kind='missing_record' if left is None or right is None else 'numeric_or_blank' if left[0]!=right[0] else 'flags_only'
                counts[k[1][0]+':'+kind]+=1
                epochs.add(k[0])
                if left is not None and right is not None:
                    transitions[repr((left[1],right[1]))]+=1
                if kind!='flags_only':
                    examples.append(dict(key=k,old=left,alternate=right))
            comparisons.append(dict(receiver=receiver,anchor=name,counts=dict(counts),changed_epochs=sorted(epochs),
                flag_transitions=dict(transitions),nonflag_differences=examples,gps_epochs_equal=old['epochs']==new['epochs'],
                clock_fields_and_epoch_flags_equal=ca==cb))
    native=[a.e.load(p/'summary.json') for p in (a.OLD,a.FOLLOW,a.OUT,SLOTS)]
    # The last run captured all earlier research files before and after its own work.
    prior=a.e.load(SLOTS/'research-after.json')
    prior_match=all(a.e.fingerprint(p)==v for p,v in prior.items())
    processes=[a.e.load(p) for root in (a.OLD,a.FOLLOW,a.OUT,SLOTS) for p in root.rglob('process.json')]
    processes_safe=all(p.get('reaped') and not p.get('timed_out') and not p.get('cancelled') and
        not p.get('size_limit_exceeded') and (p['returncode']==0 or p['argv'][1:]==['-?']) for p in processes)
    summary=dict(schema='stage47d.final.v1',regression=regression,regression_source_match_now=source_match,
        protected_count=len(current),protected93_unchanged=current==protected,prior_research_unchanged=prior_match,
        native_summary_errors=[s.get('errors',[]) for s in native],native_process_count=len(processes),
        native_processes_reaped_and_bounded=processes_safe,alternate_control_differences=comparisons,
        limitation='Diagnostic gate only; working converter/profile unchanged. Common-control differences are NOT treated as equivalence.')
    summary['audit_passed']=(regression['passed'] and source_match and current==protected and len(current)==93
        and prior_match and processes_safe and all(not s.get('errors') for s in native))
    a.e.write(OUT/'inventory-final.json',current)
    a.e.write(OUT/'summary.json',summary)
    print(summary['audit_passed'],regression,flush=True)
    return 0 if summary['audit_passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
