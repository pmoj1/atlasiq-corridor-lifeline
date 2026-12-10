"""Persistent fictional demonstration network, separate from live intelligence.

Single demonstration tenant only; this is not customer tenant authorization.
"""
from datetime import datetime, timezone
import json
import uuid

TENANT = str(uuid.uuid5(uuid.NAMESPACE_URL, 'atlasiq:fictional-demo-tenant'))


def identifier(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'atlasiq:demo:' + key))


class Domain:
    def __init__(self, store):
        self.store = store
        now = datetime.now(timezone.utc).isoformat()
        site = identifier('mine')
        seed = {
            'tenant': [('demo-tenant', {'name': 'AtlasIQ demonstration workspace'})],
            'sites': [('mine', {'name': 'Demonstration Gold Mine', 'region': 'West Africa', 'lat': 7.2, 'lon': -5.6})],
            'assets': [('mine', {'name': 'Demo mine', 'type': 'mine', 'lat': 7.2, 'lon': -5.6}),
                       ('depot', {'name': 'Regional depot', 'type': 'depot', 'lat': 6.1, 'lon': -4.7}),
                       ('supplier', {'name': 'Coastal supplier', 'type': 'supplier', 'lat': 5.3, 'lon': -4.0}),
                       ('alternative', {'name': 'Alternative depot', 'type': 'depot', 'lat': 6.0, 'lon': -6.5})],
            'suppliers': [('supplier-coastal', {'name': 'Fictional coastal fuel supplier', 'asset_id': identifier('supplier')}),
                          ('supplier-alternative', {'name': 'Fictional alternative supplier', 'asset_id': identifier('alternative')})],
            'routes': [('primary-route', {'name': 'Illustrative coastal supply corridor', 'geometry_kind': 'schematic',
                         'coordinates': [[-4.0, 5.3], [-4.7, 6.1], [-5.6, 7.2]], 'operating_status': 'unverified'}),
                       ('alternative-route', {'name': 'Illustrative alternative corridor', 'geometry_kind': 'schematic',
                         'coordinates': [[-6.5, 6.0], [-5.6, 7.2]], 'operating_status': 'unverified'})],
            'resources': [('diesel', {'name': 'Diesel', 'unit': 'L', 'consumption_unit': 'L/hour',
                          'inventory_l': 96000, 'reserve_l': 0, 'consumption_lph': 2500,
                          'observation_basis': 'Fictional seed assumption, not a verified tank reading'})],
            'shipments': [('diesel-delivery', {'name': 'Fictional diesel delivery', 'resource_id': identifier('diesel'),
                           'supplier_id': identifier('supplier-coastal'), 'route_id': identifier('primary-route'),
                           'quantity_l': 120000, 'eta_hours': 48, 'status': 'scenario_assumption', 'confirmed': False})],
            'incidents': [('weather-delay', {'name': 'Synthetic weather-related delivery delay', 'state': 'open', 'version': 1,
                           'route_id': identifier('primary-route'), 'resource_id': identifier('diesel'),
                           'verification': 'synthetic_unverified', 'severity_basis': 'Fictional scenario; no live closure established'})],
            'dependencies': [('fuel-production', {'from_id': identifier('diesel'), 'to_id': identifier('mine'),
                              'relationship': 'Assume fuel exhaustion halts production in this scenario only'})]}
        with store.connect() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS domain_records (kind TEXT, id TEXT, tenant_id TEXT, payload TEXT, PRIMARY KEY(kind,id));'
                             'CREATE TABLE IF NOT EXISTS domain_audit (id TEXT PRIMARY KEY, tenant_id TEXT, payload TEXT);')
            old = db.execute('SELECT payload FROM domain_records WHERE kind=? AND id=?', ('tenant', identifier('demo-tenant'))).fetchone()
            if old:
                corrected = json.loads(old[0])
                corrected['id'] = TENANT
                db.execute('UPDATE domain_records SET id=?,payload=? WHERE kind=? AND id=?',
                           (TENANT, json.dumps(corrected), 'tenant', identifier('demo-tenant')))
            for kind, records in seed.items():
                for key, data in records:
                    record = dict(data, id=TENANT if kind == 'tenant' else identifier(key), key=key, tenant_id=TENANT,
                                  site_id=site if kind != 'tenant' else None, simulated=True,
                                  source='AtlasIQ fictional demonstration seed', created_at=now, updated_at=now)
                    db.execute('INSERT OR IGNORE INTO domain_records VALUES (?,?,?,?)', (kind, record['id'], TENANT, json.dumps(record)))

    def network(self):
        result = {kind: [] for kind in ('sites', 'assets', 'suppliers', 'routes', 'resources', 'shipments', 'incidents', 'dependencies')}
        with self.store.connect() as db:
            for kind, raw in db.execute('SELECT kind,payload FROM domain_records WHERE tenant_id=? ORDER BY kind,id', (TENANT,)):
                row = json.loads(raw)
                if kind == 'tenant':
                    result['tenant'] = row
                else:
                    result[kind].append(row)
        result['graph'] = dependency_graph(result)
        return result

    def transition(self, incident_id, body):
        transitions = {'open': {'acknowledged'}, 'acknowledged': {'investigating', 'open'},
                       'investigating': {'review'}, 'review': {'resolved', 'investigating'}, 'resolved': {'open'}}
        if not all(isinstance(body.get(k), str) and 0 < len(body[k].strip()) <= 1000 for k in ('actor', 'reason', 'state')):
            raise ValueError('State, actor and reason required')
        if type(body.get('expected_version')) is not int or body['expected_version'] < 1:
            raise ValueError('expected_version must be a positive integer')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM domain_records WHERE kind=? AND id=? AND tenant_id=?', ('incidents', incident_id, TENANT)).fetchone()
            if not row:
                raise ValueError('Incident not found')
            current = json.loads(row[0])
            if body.get('expected_version') != current['version'] or body['state'] not in transitions[current['state']]:
                raise ValueError('Invalid transition or stale incident version')
            at = datetime.now(timezone.utc).isoformat()
            audit = {'id': str(uuid.uuid4()), 'incident_id': incident_id, 'from_state': current['state'],
                     'state': body['state'], 'actor': body['actor'], 'reason': body['reason'], 'at': at,
                     'notice': 'Self-reported demonstration review; no external action executed.'}
            current.update(state=body['state'], version=current['version'] + 1, updated_at=at)
            db.execute('UPDATE domain_records SET payload=? WHERE kind=? AND id=? AND tenant_id=?', (json.dumps(current), 'incidents', incident_id, TENANT))
            db.execute('INSERT INTO domain_audit VALUES (?,?,?)', (audit['id'], TENANT, json.dumps(audit)))
        return {'incident': current, 'audit': audit}


def dependency_graph(network):
    """Only persisted foreign keys and explicit dependencies become graph edges.

    Direction traces potential upstream supply dependencies, never verifies impact.
    site_id is ownership context and is deliberately not treated as a causal edge.
    """
    nodes = {}
    for kind in ('sites', 'assets', 'suppliers', 'routes', 'shipments', 'resources', 'incidents'):
        for record in network.get(kind, []):
            key = record['id']
            if key in nodes:
                nodes[key]['record_kinds'].append(kind)
            else:
                nodes[key] = dict(record, kind=kind, record_kinds=[kind])
    edges, gaps = [], []
    def edge(start, end, relationship, record, field):
        if start not in nodes or end not in nodes:
            gaps.append({'record_id': record['id'], 'field': field,
                         'reason': 'Relationship target is missing from this workspace'})
            return
        edges.append({'id': str(uuid.uuid5(uuid.NAMESPACE_URL, record['id'] + ':' + field)),
                      'from_id': start, 'to_id': end, 'relationship': relationship,
                      'record_id': record['id'], 'field': field,
                      'simulated': bool(record.get('simulated')),
                      'source': record.get('source'), 'verification': 'scenario_assumption'})
    for record in network.get('suppliers', []):
        if record.get('asset_id'):
            edge(record['asset_id'], record['id'], 'Supplier facility', record, 'asset_id')
    for record in network.get('shipments', []):
        for field, relationship in (('supplier_id', 'Supplies shipment'), ('route_id', 'Shipment uses route')):
            if record.get(field):
                edge(record[field], record['id'], relationship, record, field)
        if record.get('resource_id'):
            edge(record['id'], record['resource_id'],
                 'Confirmed replenishment' if record.get('confirmed') else 'Unconfirmed scenario replenishment',
                 record, 'resource_id')
    for record in network.get('incidents', []):
        for field in ('route_id', 'resource_id'):
            if record.get(field):
                edge(record['id'], record[field], 'Scenario association / impact unverified', record, field)
    for record in network.get('dependencies', []):
        edge(record.get('from_id'), record.get('to_id'), record.get('relationship', 'Declared dependency'),
             record, 'from_id/to_id')
    return {'nodes': list(nodes.values()), 'edges': edges, 'gaps': gaps,
            'basis': 'Persisted foreign keys and declared dependencies only; no inferred live disruption.',
            'simulation': 'Fictional demonstration network; no customer operations or verified route feasibility.'}
