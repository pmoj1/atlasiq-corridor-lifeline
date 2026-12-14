"""Inspect the retained forecast probe without treating it as observations or a single run."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
from collections import defaultdict
import json, csv, hashlib
root=Path(__file__).resolve().parent
raw=(root/'jma-previous-rain-probe.raw').read_bytes()
d=json.loads(raw)
assert d['utc_offset_seconds']==0
hours=d['hourly']; assert len(hours['time'])==72
cutoff=datetime(2023,7,1,tzinfo=timezone.utc)
rows=[]; totals=defaultdict(float)
for lag in (1,2,3):
 key=f'precipitation_previous_day{lag}'
 assert d['hourly_units'][key]=='mm' and len(hours[key])==72
 for time,value in zip(hours['time'],hours[key]):
  valid=datetime.fromisoformat(time).replace(tzinfo=timezone.utc)
  nominal=valid-timedelta(days=lag)
  assert value is not None and value>=0
  totals[(lag,time[:10])]+=value
  rows.append(dict(valid_time=valid.isoformat(),lead_days=lag,rainfall_mm=value,nominal_lead_reference=nominal.isoformat(),nominal_reference_before_cutoff=nominal<cutoff,original_run_initialisation='',original_dissemination_time='',replay_eligible=False))
with (root/'forecast-probe-normalized.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader();w.writerows(rows)
summary={'raw_sha256':hashlib.sha256(raw).hexdigest(),'requested_reference':[10.3666667,-6.2166667],'returned_grid':[d['latitude'],d['longitude']],'point_is_verified_mine':False,'hourly_values':len(rows),'nominal_reference_before_cutoff':sum(r['nominal_reference_before_cutoff'] for r in rows),'confirmed_available_before_cutoff':None,'daily_totals':[{'lead_days':lag,'valid_day':day,'mm':round(v,2)} for (lag,day),v in totals.items()],'interpretation':'Fixed-lead archive values are not one frozen model run. Nominal time is derived from provider documentation, not a verified issue/receipt timestamp. No road outage timing or mine inventory establishes lead time or savings. Not passed to observation adapter.'}
(root/'forecast-probe-inspection.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary,indent=2))
