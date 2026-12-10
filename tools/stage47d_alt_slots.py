"""One-factor f4 -> f5 comparisons against immutable alternate-converter anchors."""
from pathlib import Path
import json
import stage47d_alternate as a

OUT=a.e.ROOT/'reports/stage47d-alt-slots-20261210-01'
ANCHORS=a.OUT


def main():
    OUT.mkdir(exist_ok=False)
    roots=(a.OLD,a.FOLLOW,a.PROVENANCE,ANCHORS)
    def research():
        return {str(p):a.e.fingerprint(p) for root in roots for p in root.rglob('*') if p.is_file()}
    protected=a.e.load(a.OLD/'inventory-after.json')
    before={p:a.e.fingerprint(p) for p in protected}
    if len(before)!=93 or before!=protected:
        raise ValueError('Protected inventory mismatch')
    prior=research()
    a.e.write(OUT/'inventory-before.json',before)
    a.e.write(OUT/'research-before.json',prior)
    result=dict(schema='stage47d.alternate-slots.v1',factor='-f 4 -> -f 5 only per anchor',errors=[],cases={})
    # The shared launcher confines writes to this new research namespace.
    a.OUT=OUT
    try:
        for receiver in ('X20P','F9P'):
            for name in ('mask_none_304','rinex_304'):
                anchor=ANCHORS/receiver/name
                saved=a.e.load(anchor/'process.json')
                args=saved['argv'][1:]
                index=args.index('-f')+1
                if args[index]!='4' or saved['converter']!=a.EXPECTED:
                    raise ValueError('Unexpected alternate anchor')
                args[index]='5'
                clip=a.OLD/receiver/'excerpt.ubx'
                proof=a.e.load(a.OLD/receiver/'excerpt-provenance.json')
                if a.e.fingerprint(clip)!=proof['excerpt']:
                    raise ValueError('Clip mismatch')
                folder=OUT/receiver/(name+'_f5')
                process=a.run_conversion(args,folder,clip)
                obs=a.e.parse_obs(folder/'output.obs')
                comparison=a.compare_paths(anchor/'output.obs',folder/'output.obs')
                a.e.write(folder/'obs-analysis.json',obs)
                a.e.write(folder/'comparison.json',comparison)
                result['cases'][receiver+'/'+name]=dict(process=process,requested_counts=comparison['requested_counts'],
                    beidou=comparison['alternate_beidou'],gps_epochs_equal=comparison['gps_epochs_equal'],
                    clock_fields_and_epoch_flags_equal=comparison['clock_fields_and_epoch_flags_equal'],
                    gre_equal={s:r['common_values_lli_ssi_equal'] for s,r in comparison['gre'].items()})
                print(receiver,name,json.dumps(comparison['requested_counts']),flush=True)
    except BaseException as exc:
        result['errors'].append(repr(exc))
        raise
    finally:
        after={p:a.e.fingerprint(p) for p in protected}
        after_research=research()
        result.update(protected93_unchanged=after==before,prior_research_unchanged=prior==after_research)
        result['source_fingerprint']=a.e.fingerprint(Path(__file__))
        a.e.write(OUT/'inventory-after.json',after)
        a.e.write(OUT/'research-after.json',after_research)
        a.e.write(OUT/'summary.json',result)


if __name__=='__main__':
    main()
