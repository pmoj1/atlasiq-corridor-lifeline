"""Offline initial reproduction; no external request or main data modification."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json,tempfile
from unittest.mock import patch
from corridor_lifeline.mining_monitor import Monitor

now=datetime(2026,12,10,0,1,tzinfo=timezone.utc)
with tempfile.TemporaryDirectory(prefix='atlasiq-freshness-audit-') as folder:
 monitor=Monitor(Path(folder)/'monitor.json')
 monitor.weather={'status':'ok','fetched_at':(now-timedelta(seconds=60)).isoformat(),'model_run_at':None,
  'sites':[{'name':'Clearly synthetic time-window fixture','hours':[{'time':(now-timedelta(hours=2)+timedelta(hours=i)).isoformat(),'rain_mm':0} for i in range(48)]}]}
 before=json.dumps(monitor.weather,sort_keys=True)
 with patch('corridor_lifeline.mining_monitor.utcnow',return_value=now):result=monitor.status()
 output={'fixture':'Synthetic forecast timestamps, no source/model call','check_at':now.isoformat(),'fetch_age_seconds':60,'forecast_window_contains_now':True,'actual_status':result['status'],'original_snapshot_unchanged':before==json.dumps(monitor.weather,sort_keys=True),'finding':'Fresh retrieval and continuing48-hourvalidwindow are marked stale because policy agesfirstforecastframe. Model initialization unknown must remain distinct.'}
 monitor.stop()
Path('artifacts/backend-audit/lead/freshness-initial.json').write_text(json.dumps(output,indent=2)+'\n')
print(json.dumps(output,indent=2))
