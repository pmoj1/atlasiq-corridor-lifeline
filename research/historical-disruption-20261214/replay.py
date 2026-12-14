"""Offline research harness. Calls existing AtlasIQ functions without patching them.

Run from the repository root: .venv/bin/python research/historical-disruption-20261214/replay.py --out /tmp/atlasiq-historical-replay
"""
import argparse
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from corridor_lifeline.__main__ import load_config, run_once
from corridor_lifeline.adapters import timestamp
from corridor_lifeline.mining import calculate_continuity
from corridor_lifeline.roadwatch import assess

HERE=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if args.out.exists():
        raise SystemExit('Refusing to overwrite an existing replay output directory')
    args.out.mkdir(parents=True)
    baseline=json.loads((HERE/'code-before.json').read_text())
    for name,digest in baseline['files'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
            raise SystemExit('Product code differs from audited version: '+name)
    config=load_config(HERE/'inputs/config.json')
    # Same 180-minute warning freshness limit as existing config/live.json.
    assert config['sources'][1]['max_age_minutes']==json.loads((ROOT/'config/live.json').read_text())['sources'][1]['max_age_minutes']
    results=[];log=io.StringIO()
    cases=[
      ('conservative-date-only','2019-03-22T16:00:00Z','End of publication date in AWST; precise online time not assumed. Warning already stale.'),
      ('conditional-availability','2019-03-22T08:00:00Z','16:00 AWST; CONDITIONAL on advice being online by this time. Not a proven historical lead time.'),
      ('later-stale-check','2019-03-23T08:00:00Z','16:00 AWST next day; old warning retained but not counted. Diagnostic, not a no-disruption control.')]
    with contextlib.redirect_stdout(log):
        for name,clock,limitation in cases:
            result=run_once(config,HERE/'inputs',args.out/name,timestamp(clock))
            results.append({'run':name,'clock_utc':clock,'limitation':limitation,'level':result['level'],'score':result['score'],'components':result['components'],'coverage':result['coverage'],'issues':result['issues'],'feeds':[{'name':f['name'],'health':f['health'],'error':f.get('error')} for f in result['feeds']]})
        default_config=dict(config,warning_keywords=json.loads((ROOT/'config/live.json').read_text())['warning_keywords'])
        default_result=run_once(default_config,HERE/'inputs',args.out/'conditional-default-east-west-keywords',timestamp('2019-03-22T08:00:00Z'))
        print('Default east-west keywords:',default_result['level'],default_result['score'])
        assert default_result['score']==10 and default_result['level']=='UNKNOWN'
        try:
            calculate_continuity(json.loads((HERE/'inputs/mining-missing.json').read_text()))
            raise AssertionError('Expected missing customer data to fail validation')
        except ValueError as exc:
            mining={'status':'not assessable','exception':type(exc).__name__,'message':str(exc),'hypothetical_values_inserted':False}
            print('Missing customer inputs:',mining)
        # This path requires hourly forecasts; do not split a regional 3-day total into invented hours.
        road=assess({'road':'BHP WAIO road dependencies unknown','permit':'Historical research only','points':[]},[],timestamp(cases[0][1]),{'status':'unavailable','frames':[]})
        print('Hourly forecast path:',road)
    assert [(r['level'],r['score']) for r in results]==[('UNKNOWN',0),('WATCH',30),('UNKNOWN',0)]
    assert road['status']=='unknown' and road['draft'] is None
    summary={'executed_utc':datetime.now(timezone.utc).isoformat(),'python':sys.version,'repo':str(ROOT),'code_commit':baseline['commit'],'warning_normalization':'Manual paraphrase from local-government reproduction of BOM advice. NOT original RSS; issue time used as source time; publication clock unknown.','as_of_fetch_note':'run_once fetched_at uses supplied replay clock. Actual 2026 acquisition dates are in sources/manifest.json; simulated fetched_at is not proof of historical ingestion.','runs':results,'default_east_west_keywords':{'level':default_result['level'],'score':default_result['score'],'components':default_result['components']},'missing_customer_inputs':mining,'missing_hourly_forecast':road,'false_alarm_test':'Not performed: no paired timestamped warning AND reliable non-disruption outcome recovered. Stale run is not a false-alarm test.','product_code_unchanged':all(hashlib.sha256((ROOT/n).read_bytes()).hexdigest()==d for n,d in baseline['files'].items())}
    (args.out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    (args.out/'stdout.txt').write_text(log.getvalue())
    print(log.getvalue(),end='')
    print('Assertions passed; product code unchanged:',summary['product_code_unchanged'])

if __name__=='__main__':main()
