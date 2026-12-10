"""Authorized 2x2 edges and trace-2 diagnostics; no scientific originals changed."""
from pathlib import Path
from collections import Counter
import re
import sys
import stage47d_evidence as e

OLD = e.OUT
OUT = e.ROOT/'reports/stage47d-followup-20261204-01'

def trace_signal_counts(text):
    counts, satellites = Counter(), Counter()
    for line in text.splitlines():
        match = re.search(r'ubx rxmrawx signal error: sat=(\d+) sigid=(\d+)',line)
        if match:
            sat, sig = match.groups()
            counts[sig] += 1
            satellites[sat+':'+sig] += 1
    return dict(signal_error_counts_by_sigid={s:counts[s] for s in ('4','5','7')},
        all_signal_error_counts=dict(counts), signal_error_counts_by_sat_sigid=dict(satellites),
        limitation='Trace occurrence counts may include multiple converter passes; not unique measurements')

def trace_readback():
    rows = {}
    for path in OUT.glob('*/trace2_*/convbin.trace'):
        if path.stat().st_size > 8*1024*1024:
            raise ValueError('Trace exceeds read limit')
        rows[str(path.relative_to(OUT))] = dict(fingerprint=e.fingerprint(path),
            **trace_signal_counts(path.read_text(encoding='ascii')))
    if len(rows) != 4:
        raise ValueError('Expected four completed trace diagnostics')
    e.write(OUT/'trace-sigid-readback.json',rows)

def compare(a,b):
    return dict(gps_epochs_equal=a['epochs']==b['epochs'],
        gre_numeric_lli_ssi_equal={s:a['numeric_lli_ssi_sha256'][s]==b['numeric_lli_ssi_sha256'][s] for s in 'GRE'},
        finite_fields_left=a['finite_fields'], finite_fields_right=b['finite_fields'])

def main():
    OUT.mkdir(exist_ok=False)
    protected=e.load(OLD/'inventory-after.json')
    # Protect first evidence and all exact clips/output files as well as protected93.
    first={str(p):e.fingerprint(p) for p in OLD.rglob('*') if p.is_file()}
    def inventory():
        return {p:e.fingerprint(p) for p in protected}
    before=inventory()
    e.write(OUT/'inventory-before.json',before)
    e.write(OUT/'first-evidence-before.json',first)
    result=dict(schema='stage47d.followup.v1',errors=[],receivers={},
        scope='2x2 edges only: mask_none 3.04 vs mask_none 3.02 (version), and masked 3.04 (mask)',
        converter_source='Exact source commit unknown; diagnostic is not a fix')
    try:
        if before != protected or e.fingerprint(e.EXE)['sha256'] != e.SHA:
            raise ValueError('Protected inputs changed')
        for receiver in ('X20P','F9P'):
            folder=OUT/receiver; folder.mkdir()
            clip=OLD/receiver/'excerpt.ubx'
            proof=e.load(OLD/receiver/'excerpt-provenance.json')
            if e.fingerprint(clip) != proof['excerpt']:
                raise ValueError('Clip mismatch')
            setup=e.load(OLD/receiver/'saved-setup.json')
            cases={c['case_id']:c for c in setup['cases']}
            analyses={}
            for case_id in cases:
                if case_id=='alternate_converter':
                    continue
                obs_path=OLD/receiver/case_id/'output.obs'
                analyses[case_id]=e.parse_obs(obs_path)
                e.write(folder/(case_id+'-readback-v2.json'),dict(source=str(obs_path),fingerprint=e.fingerprint(obs_path),analysis=analyses[case_id]))
            args=cases['mask_none']['arguments'].copy()
            args[args.index('-v')+1]='3.04'
            case=dict(case_id='mask_none_304',arguments=args,factor='2x2 edges, not one-factor vs original')
            obs=e.run_case(receiver,case,clip,output=OUT)
            result['receivers'][receiver]=dict(clip=proof['excerpt'],
                version_edge=compare(analyses['mask_none'],obs),
                mask_edge=compare(analyses['rinex_304'],obs),
                original_gre_readback={k:compare(analyses['baseline'],v)['gre_numeric_lli_ssi_equal'] for k,v in analyses.items()})
            print(receiver,'mask_none_304',obs['finite_fields'],flush=True)
            # Saved help already captured from this exact converter; do not invoke help again.
            help_report=e.load(setup['report'])
            supported='-trace level' in help_report['converter']['help']['stderr']
            result['receivers'][receiver]['trace_supported_by_saved_help']=supported
            if supported:
                for name,base in [('baseline',cases['baseline']['arguments']),('mask_none_304',args)]:
                    tracecase=dict(case_id='trace2_'+name,arguments=['-trace','2']+base,factor='trace diagnostic only')
                    traced=e.run_case(receiver,tracecase,clip,output=OUT,trace=True)
                    tracefolder=folder/tracecase['case_id']
                    files=[p for p in tracefolder.iterdir() if p.suffix=='.trace']
                    lines=[]; total=0
                    for p in files:
                        if p.stat().st_size>8*1024*1024:
                            raise ValueError('Trace exceeds bounded size')
                        for line in p.read_text(encoding='ascii',errors='replace').splitlines():
                            if re.search(r'ubx.*sig|sig.*error|ubx.*error',line,re.I):
                                total+=1
                                if len(lines)<100:
                                    lines.append(line[:500])
                    e.write(tracefolder/'trace-analysis.json',dict(files={p.name:e.fingerprint(p) for p in files},
                        matching_lines=total,bounded_examples=lines,
                        comparison_to_untraced=compare(analyses['baseline'] if name=='baseline' else obs,traced),
                        limitation='Trace may report sat and sigid without proving protocol-to-binary mapping'))
    except BaseException as exc:
        result['errors'].append(repr(exc))
        raise
    finally:
        after=inventory()
        first_after={str(p):e.fingerprint(p) for p in OLD.rglob('*') if p.is_file()}
        e.write(OUT/'inventory-after.json',after)
        e.write(OUT/'first-evidence-after.json',first_after)
        result.update(protected93_unchanged=before==after,first_evidence_unchanged=first==first_after)
        e.write(OUT/'summary.json',result)

if __name__=='__main__':
    if sys.argv[1:] == ['--trace-readback']:
        trace_readback()
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit('Unknown arguments')
