"""Read-only intelligence projections over persisted runs and domain records.

Historical evidence is returned exactly as recorded. Current cache freshness is
reported separately and never retroactively refreshes an analyst's evidence.
"""
import copy
from datetime import datetime, timezone
import json
from .mining_domain import TENANT


def _summary(run):
    if run is None:
        return None
    result = run.get('result') or {}
    return {**{key: run.get(key) for key in ('id', 'status', 'started_at', 'finished_at', 'error')},
            'narrative': result.get('narrative', ''), 'artifact': result.get('artifact'),
            'error': result.get('error') or run.get('error'), 'claim_guard': result.get('claim_guard'),
            'agents': result.get('agents', []), 'rejected_drafts': result.get('rejected_drafts', []), 'model_calls': result.get('model_calls', []),
            'tool_evidence_ids': result.get('tool_evidence_ids'), 'tool_record_count': result.get('feed_record_count', len(((result.get('tool_context') or {}).get('feed_context') or {}).get('records', [])) if result.get('tool_context') else None),
            'source_snapshot_at': (run.get('snapshot') or {}).get('as_of'),
            'feed_selection': ((run.get('snapshot') or {}).get('feed_context') or {}).get('selection'),
            'provenance_url': f"/api/v1/live-agents/runs/{run['id']}/provenance"}


def source_records(snapshot):
    """Canonical IDs match the live model tools; preserve original source times."""
    records = []
    context = snapshot.get('source_context') or {}
    for item in context.get('evidence', []):
        if isinstance(item, dict):
            records.append({'kind': 'external_event', **copy.deepcopy(item)})
    weather = (snapshot.get('weather_context') or {}).get('weather') or {}
    for site in weather.get('sites', []):
        hours = site.get('hours', [])
        records.append({'id': 'weather:' + str(site.get('name')), 'kind': 'forecast',
                        'title': site.get('name'), 'lat': site.get('lat'), 'lon': site.get('lon'),
                        'url': weather.get('source_url'), 'request_url': weather.get('request_url'),
                        'model': weather.get('model'), 'observed_at': None,
                        'model_run_at': weather.get('model_run_at'), 'retrieved_at': weather.get('fetched_at'),
                        'forecast_valid_at': hours[0].get('time') if hours else None,
                        'forecast_valid_until': hours[-1].get('time') if hours else None,
                        'health': (snapshot.get('weather_context') or {}).get('status', 'unavailable'),
                        'gaps': ([] if weather.get('model_run_at') else ['Model initialization time unavailable; fetch time is not observation or model-run time.']) +
                                (['Some forecast measurements are unavailable.'] if weather.get('status') == 'partial' else []),
                        'temporal_resolution': weather.get('temporal_resolution'),
                        'precipitation_period': weather.get('precipitation_period')})
    seen = {record.get('id') for record in records}
    for item in (snapshot.get('feed_context') or {}).get('records', []):
        if isinstance(item, dict) and item.get('id') and item['id'] not in seen:
            record = copy.deepcopy(item)
            record.setdefault('kind', 'live_feed_record')
            record.setdefault('url', record.get('source_url') or record.get('event_url'))
            records.append(record)
            seen.add(record['id'])
    return records


class Intelligence:
    def __init__(self, service):
        self.service = service

    def current_freshness(self):
        snapshot = self.service.live_agents.snapshot()
        weather = snapshot.get('weather_context') or {}
        value = weather.get('weather') or {}
        context = snapshot.get('source_context') or {}
        return {'as_of': snapshot.get('as_of'), 'basis': 'Current cached source state; no source or model request performed.',
                'weather': {**{key: weather.get(key) for key in ('status', 'enabled', 'last_check_at', 'next_check_at', 'error')},
                            **{key: value.get(key) for key in ('fetched_at', 'model_run_at', 'source_url', 'request_url')},
                            'site_count': len(value.get('sites', []))},
                'feeds': {key: copy.deepcopy((snapshot.get('feed_context') or {}).get(key)) for key in ('status', 'sources', 'coverage', 'record_count', 'gaps')},
                'context': {'status': context.get('status'), 'gaps': context.get('gaps', []),
                            'error': context.get('error'), 'freshness_as_of': context.get('freshness_as_of'),
                            'evidence': [{key: entry.get(key) for key in ('id', 'url', 'health', 'observed_at', 'retrieved_at', 'age_hours', 'freshness_error')}
                                         for entry in context.get('evidence', [])]}}

    def provenance(self, run_id):
        run = self.service.live_agents.get_run(run_id)
        snapshot = copy.deepcopy(run.get('snapshot') or {})
        return {'run': _summary(run), 'recorded_snapshot': snapshot,
                'sources': source_records(snapshot), 'events': run.get('events', []),
                'model_tool_context': copy.deepcopy((run.get('result') or {}).get('tool_context')),
                'recorded_gaps': (snapshot.get('source_context') or {}).get('gaps', []) + (snapshot.get('feed_context') or {}).get('gaps', []) + snapshot.get('limitations', []),
                'current_freshness': self.current_freshness(),
                'notice': 'Recorded snapshot is immutable historical evidence; current freshness does not revalidate prior findings.'}

    def briefing(self):
        # Initializing the worker creates tables but starts no enabled model work.
        agents = self.service.live_agents
        with self.service.store.connect() as db:
            latest = db.execute('SELECT payload FROM live_agent_runs ORDER BY rowid DESC LIMIT 1').fetchone()
            success = db.execute("SELECT payload FROM live_agent_runs WHERE status='completed' ORDER BY rowid DESC LIMIT 1").fetchone()
        attempt = json.loads(latest[0]) if latest else None
        completed = json.loads(success[0]) if success else None
        snapshot = completed.get('snapshot') or {} if completed else {}
        return {'as_of': datetime.now(timezone.utc).isoformat(), 'scope': 'real-feed-intelligence',
                'latest_successful_run': _summary(completed), 'latest_attempt': _summary(attempt),
                'sources': source_records(snapshot),
                'recorded_gaps': (snapshot.get('source_context') or {}).get('gaps', []) + (snapshot.get('feed_context') or {}).get('gaps', []) + snapshot.get('limitations', []),
                'current_freshness': self.current_freshness(), 'connection': agents.connection_status(),
                'notice': 'Stored AI interpretation; latest success can predate a failed attempt. No mine impact, all-clear or operational action is established.'}

    def incident(self, incident_id):
        network = self.service.domain.network()
        incident = next((row for row in network['incidents'] if row['id'] == incident_id), None)
        if incident is None:
            raise ValueError('Incident not found')
        shipments = [row for row in network['shipments'] if row.get('resource_id') == incident.get('resource_id') or row.get('route_id') == incident.get('route_id')]
        supplier_ids = {row.get('supplier_id') for row in shipments}
        transitions = {'open': ['acknowledged'], 'acknowledged': ['investigating', 'open'],
                       'investigating': ['review'], 'review': ['resolved', 'investigating'], 'resolved': ['open']}
        return {'incident': incident, 'allowed_transitions': transitions.get(incident['state'], []),
                'related': {'resources': [row for row in network['resources'] if row['id'] == incident.get('resource_id')],
                            'routes': [row for row in network['routes'] if row['id'] == incident.get('route_id')],
                            'shipments': shipments,
                            'suppliers': [row for row in network['suppliers'] if row['id'] in supplier_ids],
                            'sites': [row for row in network['sites'] if row['id'] == incident.get('site_id')]},
                'scope': 'fictional-demo', 'execution_status': 'not_executed'}

    def audit(self, incident_id):
        self.incident(incident_id)
        with self.service.store.connect() as db:
            rows = [json.loads(row[0]) for row in db.execute('SELECT payload FROM domain_audit WHERE tenant_id=? ORDER BY rowid', (TENANT,))]
        return {'incident_id': incident_id, 'items': [row for row in rows if row.get('incident_id') == incident_id],
                'scope': 'fictional-demo'}
