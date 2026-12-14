from urllib.request import urlopen,Request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import ssl,certifi,json,hashlib
root=Path(__file__).resolve().parent
urls={
'september-quarter':'https://announcements.asx.com.au/asxpdf/20231024/pdf/05wdjlfp3qfzgf.pdf',
'august-resources':'https://announcements.asx.com.au/asxpdf/20230824/pdf/05szcmdfw3lp75.pdf',
'route-planning':'https://infodirecte.net/tengrela-plan-dexecution-transport-du-minerai-fimbiasso-usine-de-traitement-de-sissengue-presente',
'company-life-plan':'https://www.globenewswire.com/news-release/2022/03/27/2410589/0/en/perseus-mining-updates-life-of-mine-plan-for-sissingu%C3%A9-gold-mine-satellite-deposits.html',
}
def get(item):
 name,url=item;r={'id':name,'url':url,'retrieved_at':datetime.now(timezone.utc).isoformat()}
 try:
  with urlopen(Request(url,headers={'User-Agent':'AtlasIQ historical research'}),context=ssl.create_default_context(cafile=certifi.where()),timeout=25) as res:
   b=res.read(12_000_000);(root/(name+'.raw')).write_bytes(b);r.update(status=res.status,bytes=len(b),sha256=hashlib.sha256(b).hexdigest(),content_type=res.headers.get('Content-Type'))
 except Exception as e:r['error']=type(e).__name__+': '+str(e)
 return r
if __name__=='__main__':
 result=list(ThreadPoolExecutor(max_workers=4).map(get,urls.items()));(root/'retrieval-receipts.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
