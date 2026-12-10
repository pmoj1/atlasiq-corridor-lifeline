import tempfile
import unittest
from pathlib import Path
from corridor_lifeline.mining_server import Store
from corridor_lifeline.mining_domain import Domain, dependency_graph


class DomainTests(unittest.TestCase):
    def test_seed_repeatable_relationships_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'original.db')
            first = Domain(store).network()
            self.assertEqual(first, Domain(store).network())
            self.assertTrue(all(row['tenant_id'] == first['tenant']['id'] for row in first['assets']))
            resources = {r['id'] for r in first['resources']}
            self.assertIn(first['shipments'][0]['resource_id'], resources)
            self.assertFalse(first['shipments'][0]['confirmed'])
            self.assertTrue(all(r['simulated'] for r in first['assets']))
            restored = Store(Path(tmp) / 'restored.db')
            with store.connect() as source, restored.connect() as target:
                source.backup(target)
            self.assertEqual(first, Domain(restored).network())

    def test_transition_concurrency_and_illegal_jump(self):
        with tempfile.TemporaryDirectory() as tmp:
            domain = Domain(Store(Path(tmp) / 'db'))
            incident = domain.network()['incidents'][0]
            valid = {'state': 'acknowledged', 'actor': 'Demo reviewer', 'reason': 'Review only', 'expected_version': 1}
            with self.assertRaises(ValueError):
                domain.transition(incident['id'], dict(valid, expected_version=True))
            with self.assertRaises(ValueError):
                domain.transition(incident['id'], dict(valid, state='resolved'))
            result = domain.transition(incident['id'], valid)
            self.assertEqual(result['incident']['version'], 2)
            with self.assertRaises(ValueError):
                domain.transition(incident['id'], valid)
            with self.assertRaises(ValueError):
                domain.transition('unknown', valid)
            with domain.store.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM domain_audit').fetchone()[0], 1)

    def test_graph_uses_record_foreign_keys_and_reports_missing_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            network = Domain(Store(Path(tmp) / 'db')).network()
            graph = network['graph']
            ids = {node['id'] for node in graph['nodes']}
            self.assertEqual(len(ids), len(graph['nodes']))
            self.assertFalse(graph['gaps'])
            self.assertTrue(all(edge['from_id'] in ids and edge['to_id'] in ids for edge in graph['edges']))
            shipment = network['shipments'][0]
            self.assertTrue(any(edge['from_id'] == shipment['id'] and edge['to_id'] == shipment['resource_id']
                                and 'Unconfirmed' in edge['relationship'] for edge in graph['edges']))
            self.assertFalse(any(edge['field'] == 'site_id' for edge in graph['edges']))
            network['shipments'][0]['supplier_id'] = 'missing'
            bad = dependency_graph(network)
            self.assertTrue(any(gap['field'] == 'supplier_id' for gap in bad['gaps']))
            self.assertFalse(any(edge['from_id'] == 'missing' for edge in bad['edges']))
