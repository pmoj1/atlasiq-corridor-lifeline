from pathlib import Path
import subprocess,json,urllib.request,urllib.error,socket,ssl,time,concurrent.futures
hosts=['atlasiqco.com','app.atlasiqco.com','api.atlasiqco.com','demo.atlasiqco.com','docs.atlasiqco.com','status.atlasiqco.com','atlasiqai.com']
def dns(item):
 host,kind=item
 try:
  p=subprocess.run(['/usr/bin/dig','+time=2','+tries=1','+noall','+answer',host,kind],capture_output=True,text=True,timeout=4)
  return {'host':host,'type':kind,'exit_code':p.returncode,'answer':p.stdout.strip(),'error':p.stderr.strip()}
 except Exception as e:return {'host':host,'type':kind,'error_type':type(e).__name__}
def web(host):
 request=urllib.request.Request('https://'+host+'/',method='HEAD',headers={'User-Agent':'AtlasIQ-read-only-audit/1.0'})
 try:
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));start=time.perf_counter()
  with opener.open(request,timeout=6) as r:return {'host':host,'https_status':r.status,'final_url':r.url,'server':r.headers.get('Server'),'content_type':r.headers.get('Content-Type'),'ms':(time.perf_counter()-start)*1000}
 except urllib.error.HTTPError as e:return {'host':host,'https_status':e.code,'server':e.headers.get('Server'),'final_url':e.url}
 except Exception as e:return {'host':host,'error_type':type(e).__name__,'error':str(e)[:180]}
with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:answers=list(pool.map(dns,[(host,kind) for host in hosts for kind in ['A','AAAA','CNAME']]))
with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:http=list(pool.map(web,hosts))
result={'checked_at_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'method':'Read-only public DNS via dig and bounded HTTPS HEAD, normal TLS verification, no credentials or authenticated hosting access','dns':answers,'https':http,'ownership':'UNVERIFIED. DNS/HTTP reachability and hosting headers do not prove registrar, DNS or hosting-account control. No DNS changes or provisioning occurred.'}
Path('artifacts/backend-audit/stack-infra/domains.json').write_text(json.dumps(result,indent=2));print(json.dumps({'https':http,'dns_answer_records':sum(bool(row.get('answer')) for row in answers),'ownership':result['ownership']},indent=2))
