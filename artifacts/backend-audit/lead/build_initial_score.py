"""Fixed evidence-based backend scorecards; category ratings are review judgements.

No percentage here means a fraction of the full sentence-level register passed.
Missing Core/Pilot target responsibilities remain in the denominator; six Later/
Conditional choices without a demonstrated need are listed separately.
"""
from pathlib import Path
import json
base=Path('artifacts/backend-audit')
rows=json.loads((base/'stack-infra/inventory.json').read_text())['expected_inventory']
ratings={'VERIFIED':100,'PARTIALLY IMPLEMENTED':50,'INSTALLED BUT UNUSED':25,'MISCONFIGURED':0,'MISSING':0,'INCOMPATIBLE':0,'DEFERRED':0,'BLOCKED':0,'UNVERIFIED':0}
included=[r for r in rows if r['master_stage'] not in ('Later','Conditional')]
excluded=[{'id':r['id'],'software':r['software'],'reason':'Later/conditional choice has no demonstrated present requirement; not a mandatory current deployment dependency.'} for r in rows if r not in included]
tech=sum(ratings.get(r['status'],0) for r in included)/len(included)
items=[
 ('Technology stack compliance',10,tech,'All82 Core/Pilot/credential-available responsibilities; six optional/conditional items listed separately. Compatible implemented responsibilities get partial credit even without preferred package.','stack-infra/inventory.json'),
 ('Backend API',10,50,'Genuine gateway/typed routes and persistent calculations work; complete auth/users/organisations/workflows and validation/parity/readiness gaps remain.','api-db/endpoint-inventory.json'),
 ('Database infrastructure',10,25,'SQLite persists local records and rollback/restore work. PostgreSQL/PostGIS/vector, FKs, versioned migrations, tenant isolation and container lifecycle absent.','api-db/main-schema.json'),
 ('Intelligence ingestion',10,50,'Real validated point forecasts and USGS collection; source-specific caches/snapshots rather than unified durable geographic event ingestion. Broad providers absent.','lead/live-source-check.json'),
 ('Background processing',8,50,'Actual headless scheduled thread and persisted jobs; in-process lifecycle, failed live-thread recovery, independent durable broker/worker/retry gaps.','security-ai/failure-probes.json'),
 ('AI orchestration',10,25,'Bounded two-role tools/history exist; full specialist graph/RAG/fresh integrated proof/semantic support missing and manual receipts discarded.','security-ai/ai-worker-inventory.json'),
 ('Operational intelligence engines',12,50,'Mandatory continuity/finance and persisted fictional dependencies verified. Geographic causal exposure, measured observations, unit/uncertainty/full financial categories incomplete.','lead/mandatory-domain-checks.json'),
 ('Real-time communication',5,25,'Actual records polled with retained-state recovery. No authenticated SSE/WebSocket event stream, replay/outbox or exposure propagation.','security-ai/failure-matrix.md'),
 ('Security and organisation isolation',10,25,'Shared demo gate/CSRF/Host/input checks tested. OIDC/RBAC/tenancy, cloud TLS/secret governance and comprehensive security assurance absent.','security-ai/api-probes.json'),
 ('Cloud and container infrastructure',5,0,'No running container/cloud acceptance; static context omits required module. Domain ownership/access, Docker and approved release environment unavailable.','stack-infra/docker-context-proof.json'),
 ('Automated testing',5,50,'Fresh182 tests and independent API/provider/failure probes run; missing true PostGIS/Redis/tenant/container/CI/frontend end-to-end coverage.','security-ai/test-results.json'),
 ('Monitoring and recovery',5,50,'Real weather history, readiness, job/incident records and isolated actual restore; no central logs/metrics/offhost encrypted recovery and dead-worker/readiness/freshness defects.','api-db/main-backup-restore.json'),
]
categories=[dict(category=n,weight_percent=w,score_percent=s,reason=why,evidence=e) for n,w,s,why,e in items]
weights={'Backend API','Database infrastructure','Intelligence ingestion','Background processing','AI orchestration','Operational intelligence engines','Real-time communication'}
backend_items=[c for c in categories if c['category'] in weights]
# Fixed24step requirement card. Later partial/passing items are standalone
# synthetic subset checks, not a successful trace through the failed earlier steps.
demo=[100,100,0,0,0,50,50,50,50,100,100,100,25,25,50,50,25,50,25,50,50,100,100,100]
score={'baseline':'f77946e','method':'Reviewjudgements using0/25/50/75/100; all missing/incomplete/unverified target scope retained in relevant category. Weighted sum(weight*score/100). Technology mean is computed from82 fixed target responsibility rows. This is not percent of allsource clauses passed; release gates override score.','technology_denominator':len(included),'technology_components':[{'id':r['id'],'software':r['software'],'status':r['status'],'score_percent':ratings.get(r['status'],0)} for r in included],'optional_exclusions':excluded,'categories':categories,'overall_weighted_percent':sum(c['weight_percent']*c['score_percent']/100 for c in categories),'separate_scores':{'approved_technology_stack_percent':tech,'backend_functionality_percent':sum(c['weight_percent']*c['score_percent'] for c in backend_items)/sum(c['weight_percent'] for c in backend_items),'infrastructure_readiness_percent':0,'security_readiness_percent':25,'demonstration_readiness_percent':sum(demo)/len(demo)},'demo_step_scores':demo,'demo_first_failed_step':3,'readiness':'LEVEL1 — BASIC PROTOTYPE','critical_gates':['Unified event normalization/persistence and actual spatial exposure absent','PostgreSQL/PostGIS and independent durable workers not operational','Customer identity/RBAC/tenant isolation absent','Container/TLS/cloud and complete correlated24step demonstration not verified']}
(base/'initial-score.json').write_text(json.dumps(score,indent=2)+'\n')
print(json.dumps({'overall':score['overall_weighted_percent'],'separate':score['separate_scores'],'categories':[(c['category'],c['score_percent']) for c in categories]},indent=2))
