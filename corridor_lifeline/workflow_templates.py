"""Executable templates composed exclusively from implemented node handlers."""

def templates():
    kinds = [('assessment', 'data.assessment_lookup'), ('continuity', 'analytics.resource_continuity'),
             ('comparison', 'analytics.scenario_comparison'), ('review', 'control.human_approval'),
             ('report', 'output.json_artifact')]
    return [{'id': 'mining-continuity-review', 'name': 'Mining continuity and human review',
             'description': 'Saved scenario → deterministic continuity → alternatives → human review → JSON artifact. No AI or live collection.',
             'definition': {'name': 'Mining continuity and human review', 'description': 'Deterministic saved assessment review',
                'organisation_id': 'demo', 'trigger': {'type': 'manual', 'inputs': {}}, 'active': False,
                'nodes': [{'id': name, 'type': kind, 'config': {}, 'position': {'x': i * 240, 'y': 80}}
                          for i, (name, kind) in enumerate(kinds)],
                'edges': [{'source': kinds[i][0], 'target': kinds[i+1][0]} for i in range(len(kinds)-1)]}}]
