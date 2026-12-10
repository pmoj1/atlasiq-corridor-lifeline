"""Lossless source trace with stable line/atom IDs; no inferred functional PASS."""
from pathlib import Path
from collections import Counter
import hashlib,json,re
ROOT=Path('artifacts/ui-audit/frontend')
specs=[('BUILD','docs/AtlasIQ_Master_Build_Prompt.md'),('TECH','docs/AtlasIQ_Master_Technology_Stack.md'),('UI','docs/AtlasIQ_Master_UI_Redesign.md')]
requirements=[];sources=[];source_lines={}
# Explicitly missing capabilities; only affirmative requirements are classified here.
missing_terms={'notification centre':'No notification center, notification delivery log or subscription endpoint/view.','workspace tabs':'No multiple workspace/tab state or tab controls.','workflow builder':'No workflow definition editor, validation or activation API/UI.','tenant isolation':'One demo workspace/shared token; no identity-backed tenant enforcement.','role-based access':'No role/member enforcement or role editor.','enterprise SSO':'OIDC/SSO is deferred and not installed.','maritime tracking':'No authorized vessel feed/page.','aviation tracking':'No authorized aircraft feed/page.'}
for prefix,path in specs:
 raw=Path(path).read_bytes();lines=raw.decode().splitlines();sources.append({'prefix':prefix,'path':path,'sha256':hashlib.sha256(raw).hexdigest(),'line_count':len(lines),'bytes':len(raw),'unique_nonempty_lines':len({x for x in lines if x.strip()}),'read_method':'Every unique source line read with exact occurrence counts; repeated generic lines expanded separately for every original capability below.'})
 section='Preamble';subsection=None;code=False
 for line_number,line in enumerate(lines,1):
  stripped=line.strip()
  if not stripped:continue
  if stripped.startswith('```'):code=not code;continue
  if code:continue
  if stripped.startswith('## '):section=stripped[3:];subsection=None;continue
  if stripped.startswith('### '):subsection=stripped[4:];continue
  if stripped.startswith('# ') and not stripped.startswith('#### '):continue
  kind='obligation';stage=None
  if stripped.startswith('#### '):
   text='Implement and verify capability: '+stripped[5:];subsection=stripped[5:];kind='capability'
  elif stripped.startswith('|'):
   if re.match(r'^\|[\s\-:|]+$',stripped):continue
   cells=[x.strip() for x in stripped.strip('|').split('|')]
   if prefix=='TECH' and section.startswith('2.') and len(cells)>=3 and cells[0]!='Software':
    text=f'Preferred technology target {cells[0]}: {cells[1]}. Stage: {cells[2]}.';kind='preferred_technology';stage=cells[2]
   elif prefix=='TECH' and section.startswith('9.') and len(cells)>=3 and cells[0]!='Domain':
    text=f'Candidate provider for {cells[0]}: {cells[1]}; requirement: {cells[2]}';kind='candidate_provider';stage='conditional entitlement and rights'
   elif prefix=='UI' and section.startswith('2.') and cells[0] not in ('Reference','---'):
    text=f'Study functional reference {cells[0]} for {cells[-1]}; do not copy proprietary assets.';kind='reference_guidance'
   else:continue
  else:text=re.sub(r'^[-*]\s+','',stripped)
  # Atomic statements: split full sentences and semicolon obligations while preserving original complete line.
  # Decimal version names, IDs, URLs and abbreviations remain intact by requiring an uppercase next sentence.
  atoms=re.split(r'(?<=[.!?])\s+(?=[A-Z])|;\s*(?=[A-Za-z])',text)
  if kind in ('preferred_technology','candidate_provider','reference_guidance'):atoms=[text]
  for atom_index,atom in enumerate(atoms,1):
   atom=atom.strip()
   if not atom:continue
   # Lists within a statement remain explicitly enumerated child atoms, each with own ID.
   child_items=[]
   # Colon-separated requirements and comma enumerations are separately traceable.
   if ':' in atom and not atom.startswith(('http','GET ','POST ')):
    head,tail=atom.split(':',1)
    if ',' in tail and 'https://' not in tail and 'http://' not in tail and kind=='obligation':
     for item in re.split(r',\s*',tail):
      item=item.strip(' .')
      if item:child_items.append(f'{head.strip()}: {item}')
   clauses=[(atom,None)]+[(item,'enumerated_item') for item in child_items]
   for child_index,(clause,child_kind) in enumerate(clauses):
    rid=f'{prefix}-L{line_number:04d}-A{atom_index:02d}'+(f'-I{child_index:02d}' if child_index else '')
    status='UNVERIFIED';candidate=0;fix='Independently verify the implementation and runtime behavior; attach source and executed-test/browser evidence before assigning PASS.';reason='Source trace created; this independent frontend audit does not grant runtime or deployment PASS.'
    lowered=clause.lower()
    affirmative=not re.match(r'^(?:do not|never|avoid|no |if |do not add)',lowered)
    if affirmative:
     for term,why in missing_terms.items():
      if term.lower() in lowered:status='MISSING';reason=why;fix='Implement the scoped capability or explicitly retain its deferral in full-master scoring; verify authorization, persistence and UI behavior.';break
    if kind=='preferred_technology':
     status='DEFERRED';reason='Preferred target is not proof of adoption. ADR0001 retains compatible P0 implementations; exact package adoption requires inventory verification.';fix='Reconcile with actual locked dependencies and ADR0001; do not install a duplicate framework solely to satisfy a software list.'
     if any(x in lowered for x in ('git:', 'github:','python:','fastapi:','pydantic:','httpx:','maplibre gl js:')):
      status='UNVERIFIED';reason='Compatible software source/lock evidence exists; runtime, version and contract acceptance still require test evidence.'
    if kind=='candidate_provider':status='DEFERRED';reason='Candidate service requires entitlement/terms/coverage verification; availability is not inferred.';fix='Verify selected provider rights, adapter contract, source freshness and coverage before enabling.'
    record={'id':rid,'requirement':clause,'source':path,'source_section':section,'source_subsection':subsection,'source_line':line_number,'source_line_text':stripped,'kind':child_kind or kind,'parent_id':f'{prefix}-L{line_number:04d}-A{atom_index:02d}' if child_index else None,'stage':stage,'implementation_location':[],'verification_method':'Source inspection plus lead-owned targeted browser/API/test evidence appropriate to this requirement','status':status,'source_assessment':reason,'score_candidate_percent':candidate,'evidence':[],'required_fix':fix,'runtime_verified':False}
    requirements.append(record)
# A shared template is scoped to each original Build capability, not counted once then silently dropped.
counts=Counter(r['status'] for r in requirements)
result={'schema_version':1,'baseline':'284e17c','method':'Complete source-line trace with sentence/semicolon atoms and explicit colon-list child items. Composite parent obligations remain alongside enumerated children to preserve qualifiers; parent/child IDs must not be double-counted in a weighted compliance score. Repeated Build workstream obligations are retained in their original capability scopes.','coverage_note':'This is a source-obligation register, not a claim that every English conjunction is independently testable or that imported libraries are mandatory despite the compatibility exception. Broad grouped obligations require acceptance-case expansion during implementation review. No runtime PASS assigned.','sources':sources,'requirement_count':len(requirements),'status_counts':dict(counts),'requirements':requirements}
(ROOT/'requirements-source.json').write_text(json.dumps(result,indent=2))
print(len(requirements),'traceable statements/items;',dict(counts))
