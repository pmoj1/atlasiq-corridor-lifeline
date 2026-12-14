"""Bounded public archive probes; no credentials, model calls or product changes."""
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.parse import urlencode
from urllib.error import HTTPError
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import json, hashlib
root=Path(__file__).resolve().parent
params=dict(latitude=10.3666667,longitude=-6.2166667,start_date='2023-07-01',end_date='2023-07-03',hourly='precipitation_previous_day1,precipitation_previous_day2,precipitation_previous_day3',models='jma_gsm',timezone='UTC')
urls={
'jma-previous-rain-probe':'https://previous-runs-api.open-meteo.com/v1/forecast?'+urlencode(params),
'acmad-june-outlook':'https://acmad.org/wp-content/uploads/2019/03/PRESASS_2023_UPDATE_STATEMENT-1.pdf',
'sissingue-stockpile-release':'https://wcsecure.weblink.com.au/pdf/PRU/02701183.pdf',
}
def fetch(item):
 name,url=item
 receipt={'name':name,'url':url,'retrieved_at':datetime.now(timezone.utc).isoformat(),'historical_available_at':None,'replay_eligible':False}
 try:
  with urlopen(Request(url,headers={'User-Agent':'AtlasIQ historical evidence research'}),timeout=25) as r:
   data=r.read(8_000_000);receipt.update(status=r.status,content_type=r.headers.get('Content-Type'),sha256=hashlib.sha256(data).hexdigest(),bytes=len(data))
   (root/(name+'.raw')).write_bytes(data)
   if 'json' in receipt['content_type']:
    obj=json.loads(data); hours=obj.get('hourly',{})
    receipt['non_null_counts']={k:sum(v is not None for v in vals) for k,vals in hours.items() if k!='time'}
 except Exception as e:
  receipt.update(error=type(e).__name__+': '+str(e))
  if isinstance(e,HTTPError):
   body=e.read();(root/(name+'.error.txt')).write_bytes(body);receipt['response_body']=body.decode('utf8','replace')[:1000]
 return receipt
if __name__=='__main__':
 receipts=list(ThreadPoolExecutor(max_workers=3).map(fetch,urls.items()))
 (root/'retrieval-receipts.json').write_text(json.dumps(receipts,indent=2)+'\n')
 print(json.dumps(receipts,indent=2))
