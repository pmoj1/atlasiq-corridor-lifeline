from pathlib import Path
import json
ROOT=Path('artifacts/ui-audit/frontend')
pages=json.loads((ROOT/'requested-pages.json').read_text())
# Mapping proves source presence only. It does not grant a runtime/visual PASS.
mapping={
'Global Command Centre':('command','view','Global/site scope, geographic map, incident/context queue, recorded AI brief and execution','Geographic exposure matching, richer filters, affected-shipment metrics, connected notifications'),
'Executive Overview':('executive','view','Assessment briefing, decision summary, actual historical live-analysis context and text export','Portfolio posture, multi-site rollup, changes, permission-scoped reports'),
'Global Intelligence':('intelligence','view','USGS source register, point forecast model, source provenance, recorded model analysis','News/geopolitics/infrastructure/fire integrations, category/region/time filters and deduplication UX'),
'Weather Intelligence':('intelligence','subpanel','Four illustrative real AIFS forecast points, hourly chart/matrix, time slider and weather monitor','Observed weather, radar, hazard polygons, ensembles, spatial corridor overlays and model uncertainty'),
'Mining Operations':('operations','view','Backend-seeded fictional assets, resource/site relations, asset inspector and dependency graph','Customer operations, commodity/operating-status controls, validated telemetry and onboarding'),
'Logistics Operations':('operations','subpanel','Incoming synthetic shipment register and stored dependencies','Dedicated logistics view, shipment editing, carrier/events/status exceptions and observed movements'),
'Operational Digital Twin':('operations','subpanel','Graph assembled from persisted foreign keys with upstream/downstream traversal','Operational observations/history and complete plant/process/tank models; editable ontology'),
'Assets':('operations','subpanel','Backend asset table, map/list/graph selection and inspector','Asset CRUD, history, live status, tenant/role policy and pagination'),
'Suppliers':('operations','subpanel','Stored supplier nodes and synthetic shipment dependency','Dedicated supplier profile/table, lead-time record, capacity and verified relationships'),
'Shipments':('operations','subpanel','Stored incoming shipment quantity/ETA/confirmation and trace button','Shipment detail route, lifecycle/carrier/observations and exception management'),
'Transport Corridors':('command','subpanel','Stored schematic supply route polylines and graph relationships','Route details/selection on map, authoritative geometry, spatial/temporal hazard intersection and clearance'),
'Critical Resources':('continuity','subpanel','One synthetic diesel resource and editable inventory/consumption scenario','Multi-resource/tank measurements, authorized records, uncertainty and live inventory'),
'Mine Continuity Engine':('continuity','view','Saved deterministic inventory plan, reserve/depletion distinction, arrivals/rates/capacity, API sensitivity','Historical observations, production uncertainty and customer-linked automatic forecasts'),
'Financial Exposure':('resolve','subpanel','Deterministic downtime exposure, option costs, net avoidance, currency and partial-cost disclosures','Dedicated financial terminal, sortable concentration/waterfall tables and full margin/revenue/cost categories'),
'Scenario Modelling':('continuity','subpanel','Explicit recalculation, saved assessments, planning schedules and 15-cell sensitivity','Scenario naming/version comparison and supported uncertainty/optimistic/pessimistic assumptions'),
'Dependency Intelligence':('operations','subpanel','Stored graph relationships, upstream/downstream traversal and source inspector','Validated external-event spatial causation, temporal exposure and production consequence graph'),
'AI Command Centre':('agents','subpanel','Provider configuration, bounded live-feed roles, real runs/tool receipts, manual investigation jobs','Unified nine-role roster, role permissions, assignments and full orchestration graph'),
'Agent Workforce':('agents','subpanel','Actual Sentinel/Auditor live results and deterministic job actor events','Atlas Prime/Vanguard/Navigator/Supply/Quant/Oracle/Resolve full role implementations and roster'),
'Investigation Workspace':('investigations','view','Stored calculation/source investigation, tool timeline, optional AI and explicit unavailable states','Conversation/history/entity three-column workspace, cancellation, replay/SSE and scoped retrieval'),
'Automation Centre':('agents','subpanel','Monitor enable/pause and bounded changed-feed AI enable/pause','Workflow creation/editing/test/permissions and schedule/trigger management'),
'Incident Centre':('investigations','subpanel','First seeded incident detail, allowed versioned transitions and immutable chronology','Incident inbox/list, creation/assignment/owner/severity/filtering and source-triggered detection'),
'Contingency Planning':('resolve','view','Option comparison and explicit model/cost/feasibility limitations','Verified alternatives/reroutes/expediting and full constraint analysis'),
'Decision Centre':('resolve','subpanel','Planning approve/reject, self-reported reviewer/reason, SQLite audit and history','Identity-backed approver roles, assignment and verified outcomes; no external action performed'),
'Operational Reports':('executive','subpanel','Readable executive report and text/JSON download','Report catalog/versioning/scheduling/permissions and document output formats'),
'Data Sources':('intelligence','subpanel','Evidence register, provenance dialog, model/feed ages and source health','Provider registry/admin page, quotas, ingestion history and permission controls'),
'Integrations':('agents','subpanel','Local OpenAI key/model setup and current-key verification status','Integration center and licensed/customer connector management; secure cloud secret administration'),
'System Health':('command','subpanel','Shell connection/freshness status, monitor state and API readiness endpoint','Dedicated service/worker/database/latency/error/backup monitoring dashboard'),
'Audit Logs':('agents','subpanel','Saved assessment/approval history, job events and incident audit subpanel','Central filterable access/configuration/security audit with retention/export and role controls')}
missing={
'Regional Intelligence':'No dedicated regional route or region-filtered feed.',
'Geopolitical Intelligence':'No geopolitical adapter, event table, map relevance or dedicated route.',
'Infrastructure Intelligence':'Legacy rail/road desk exists separately; no unified infrastructure page or authorized closure feed.',
'Maritime Intelligence':'No authorized AIS feed, observed vessel positions, trails, identifiers or page.',
'Aviation Intelligence':'No authorized ADS-B feed, observed flight positions, trails, identifiers or page.',
'News Intelligence':'No licensed news/GDELT adapter, deduplication feed or page.',
'Risk Forecasting':'Weather point forecasts and synthetic deterministic planning are not a calibrated operational risk-forecasting page.',
'Knowledge Base':'No authorized document ingestion/search/retrieval page or semantic index.',
'Workflow Builder':'No node editor, graph validation, activation, safe test execution or workflow API.',
'Alerts':'Email drafts in legacy prototype are not a connected alerts page, subscriptions or delivered notifications.',
'Organisation Settings':'No organisation selection/settings/tenant management page.',
'User Management':'No identity-backed users, memberships, roles or administration page.',
'Security':'No security administration page; shared demo token is not OIDC/RBAC/SSO.'}
items=[]
for index,(group,name) in enumerate(pages,1):
 exists=name in mapping
 if exists:
  view,kind,observed,gaps=mapping[name]; implementation=[f'corridor_lifeline/dashboard_assets/mining.html#view-{view}','corridor_lifeline/dashboard_assets/mining.js:12']
  route=f'/#{view}';exists_as='implemented_shared_view' if kind=='view' else 'partial_subpanel_only';required=gaps
 else:view=kind=None;observed='No matching implemented view found in the eight-view source inventory.';gaps=missing[name];implementation=['corridor_lifeline/dashboard_assets/mining.js:12'];route=None;exists_as='missing';required=gaps+' Implement only after scope/priority and required data/provider rights are established.'
 items.append({'id':f'PAGE-{index:02}','category':group,'page':name,'exists':exists,'exists_as':exists_as,'route':route,'implementation':implementation,'follows_new_design_system':'shared Atlas token rules present; computed styles not independently inspected' if exists else 'not_applicable','visually_complete':'UNVERIFIED' if exists else 'MISSING','controls_work':'UNVERIFIED: source handlers present; lead browser evidence required' if exists else 'MISSING','backend_communication':'UNVERIFIED: API handlers referenced; network response evidence required' if exists else 'MISSING','data_mode':('real public forecast/context and historical AI; internal operations explicitly synthetic' if view in ('command','intelligence','agents','investigations','executive') else 'persisted fictional operational data / deterministic scenario'),'meets_original_specification':'PARTIAL_SOURCE_CANDIDATE' if exists else 'MISSING','observed_source_capabilities':observed,'missing_functionality':gaps,'identified_defects':([] if not exists else ['Runtime/visual verification pending; broader page requirements not fully implemented.']),'required_corrective_actions':required,'status':'UNVERIFIED' if exists else 'MISSING','verification_scope':'read-only source inventory, not runtime PASS','intentionally_deferred':name in missing,'deferral_evidence':'docs/adr/0001-incremental-platform-migration.md; docs/master-feature-status.md (broad P1/P2 deferral, not founder approval of every individual module)','incorrectly_claimed_complete':'No blanket completion accepted; page presence never inferred from a related subpanel.'})
result={'baseline':'284e17c','authority':'User compliance directive section 9','requested_page_count':len(items),'implemented_top_level_view_count':8,'mapped_view_or_partial_subpanel_count':sum(i['exists'] for i in items),'missing_page_count':sum(not i['exists'] for i in items),'runtime_pass_count':0,'note':'The user list contains 41 requested pages, not 45. A subpanel is explicitly not a complete dedicated page. Separate original Australia desk is preserved at port8770 with legacy design; it is not counted as a new shared-shell page. Intentional deferral does not remove an item from full master compliance.','pages':items}
(ROOT/'page-inventory.json').write_text(json.dumps(result,indent=2))
print(json.dumps({k:v for k,v in result.items() if k!='pages'},indent=2))
