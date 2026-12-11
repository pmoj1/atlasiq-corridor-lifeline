import subprocess,pathlib,re,json
root=pathlib.Path.cwd()
def git(*args):return subprocess.check_output(['git',*args],text=True).splitlines()
paths=sorted(set(git('diff','--name-only','origin/main')+git('ls-files','--others','--exclude-standard')))
patterns={'openai_key':r'\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{24,}','github_token':r'\b(?:ghp_|github_pat_)[A-Za-z0-9_]{24,}','private_key':r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----','aws_key':r'\bAKIA[0-9A-Z]{16}\b','credential_assignment':r'(?i)["\x27]?(?:api_key|apiKey|csrf|session_token|access_token|authorization)["\x27]?\s*[:=]\s*["\x27]([^"\x27\n]{24,})["\x27]'}
hits=[];forbidden=[];scanned=0;binary=0;total=0
for name in paths:
 p=root/name
 if not p.is_file() or name.endswith('scan_delta.py'):continue
 if re.search(r'(^|/)(?:node_modules|\.venv|\.env|auth-token)(/|$)|\.(?:sqlite3?|db|pem|key)(?:-|$)',name):forbidden.append(name)
 raw=p.read_bytes();total+=len(raw)
 if b'\0' in raw[:8192]:binary+=1;continue
 try:text=raw.decode('utf-8')
 except UnicodeDecodeError:binary+=1;continue
 scanned+=1
 for kind,pattern in patterns.items():
  count=len(re.findall(pattern,text))
  if count:hits.append({'path':name,'type':kind,'matches':count})
result={'baseline':'origin/main','candidate_paths':len(paths),'text_files_scanned':scanned,'binary_files_not_text_scanned':binary,'bytes_considered':total,'forbidden_runtime_paths':forbidden,'candidate_matches':hits,'note':'Candidate matches require source review; no matched values printed. Images not OCR scanned. No credentials file read outside publication delta.'}
(root/'artifacts/claude-office/review/publication-delta-scan.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
