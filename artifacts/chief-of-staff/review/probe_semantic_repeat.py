"""Offline proof that an unresolved semantic defect cannot loop or vanish."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_tools import ChiefExecutor

with tempfile.TemporaryDirectory() as directory:
    calls = []
    auditor = ChiefExecutor(SimpleNamespace())
    def execute(role, task, execution):
        calls.append((role, task['revision']))
        if role == 'auditor':
            return auditor._audit(execution)
        output = {'status': 'completed', 'summary': 'Offline deterministic evidence check.',
                  'evidence_ids': ['source:one'], 'gaps': [], 'issues': []}
        if role == 'sentinel':
            output['artifacts'] = {'chief_review': {'issues': [{'role': 'supply',
                'defect': 'Recorded input needs a source timestamp.',
                'expected_output': 'Supply the missing source timestamp.', 'correctable': True}]}}
        return output
    engine = ChiefOfStaff(Path(directory) / 'ledger.sqlite3', executor=execute)
    case = engine.create('Inspect the offline source timestamp.', roles=['sentinel', 'supply'],
                         context={'evidence_ids': ['source:one']})
    for _ in range(30):
        engine.step(case['id']); result = engine.get(case['id'])
        if result['state'] not in ('queued', 'running', 'under_review', 'revision_requested'):
            break
    assert result['state'] == 'waiting_for_evidence', result['state']
    assert result['cycle'] == 2, result['cycle']
    assert calls == [('sentinel', 0), ('supply', 0), ('auditor', 0), ('supply', 1), ('auditor', 1)], calls
    assert any('Repeated identical defect' in issue.get('stop_reason', '') for issue in result['reviews'][-1]['issues'])
    print({'state': result['state'], 'cycles': result['cycle'], 'calls': calls, 'model_calls': 0})
    engine.close()
