"""Closed, deterministic workflow node registry; no dynamic code or providers."""
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool
from .mining import calculate_continuity, compare_contingencies

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

class EmptyConfig(Strict):
    pass

class ConditionConfig(Strict):
    path: str = Field(min_length=1, max_length=160, pattern=r'^[A-Za-z0-9_.-]+$')
    operator: Literal['eq', 'gt', 'gte', 'lt', 'lte'] = 'eq'
    value: str | FiniteFloat | StrictBool | None = None

class ApprovalConfig(Strict):
    requested_action: str = Field(default='Review the deterministic scenario; no external action will be executed.', max_length=500)

CONFIGS = {
    'data.assessment_lookup': EmptyConfig,
    'analytics.resource_continuity': EmptyConfig,
    'analytics.scenario_comparison': EmptyConfig,
    'control.condition': ConditionConfig,
    'control.join': EmptyConfig,
    'control.human_approval': ApprovalConfig,
    'output.json_artifact': EmptyConfig,
}
NAMES = ['Saved assessment', 'Resource continuity', 'Contingency comparison', 'Condition', 'Join all branches', 'Human approval', 'JSON artifact']

def registry():
    return [{'type': key, 'name': name, 'description': {
        'data.assessment_lookup': 'Read the saved assessment snapshot by assessment_id.',
        'analytics.resource_continuity': 'Invoke the authoritative deterministic continuity calculator.',
        'analytics.scenario_comparison': 'Invoke the authoritative contingency comparison.',
        'control.condition': 'Evaluate a bounded field comparison without code execution.',
        'control.join': 'Wait for all upstream branches; branches execute sequentially.',
        'control.human_approval': 'Pause for an explicit locally recorded human decision.',
        'output.json_artifact': 'Persist a JSON result with scenario provenance.'}[key],
        'category': key.split('.')[0], 'enabled': True, 'version': 1,
        'config_schema': CONFIGS[key].model_json_schema(),
        'input_schema': {'type': 'object'}, 'output_schema': {'type': 'object'},
        'side_effects': 'local_approval' if 'approval' in key else 'local_artifact' if 'artifact' in key else 'read_only',
        'cost': 'no_model_calls', 'permissions': ['demo_workflow'], 'idempotent': True,
        'timeout_seconds': 60, 'retry_policy': 'Expired deterministic node claim may be replayed.'}
        for key, name in zip(CONFIGS, NAMES)]

def resolve(data, path):
    if len(path.split('.')) > 8:
        raise ValueError('Field reference is too deep')
    value = data
    for key in path.split('.'):
        if not isinstance(value, dict) or key not in value:
            raise ValueError('Condition field is unavailable')
        value = value[key]
    return value

def compare(value, operator, expected):
    if operator == 'eq':
        return type(value) is type(expected) and value == expected or (
            type(value) in (int, float) and type(expected) in (int, float) and value == expected)
    if type(value) not in (int, float) or type(expected) not in (int, float):
        raise ValueError('Ordered comparison requires numerical values')
    return {'gt': lambda: value > expected, 'gte': lambda: value >= expected,
            'lt': lambda: value < expected, 'lte': lambda: value <= expected}[operator]()

def execute_node(kind, config, inputs, outputs, service):
    if kind == 'data.assessment_lookup':
        return service.store.load(inputs['assessment_id'])
    if kind in ('analytics.resource_continuity', 'analytics.scenario_comparison'):
        assessments = [value for value in outputs.values() if isinstance(value, dict) and 'scenario' in value]
        if not assessments:
            raise ValueError('A completed upstream saved assessment is required')
        scenario = assessments[0]['scenario']
        if kind == 'analytics.resource_continuity':
            return calculate_continuity(scenario['inputs'])
        return compare_contingencies(scenario['inputs'], scenario.get('options', []))
    if kind == 'control.condition':
        observed = resolve({'inputs': inputs, **outputs}, config['path'])
        return {'matched': compare(observed, config['operator'], config['value']), 'observed': observed,
                'operator': config['operator'], 'expected': config['value']}
    if kind == 'control.join':
        return {'joined': True, 'execution_mode': 'sequential_dependency_join'}
    if kind == 'output.json_artifact':
        return {'inputs': inputs, 'node_outputs': outputs,
                'notice': 'Deterministic saved scenario analysis; no provider collection or external action.'}
    raise ValueError('Unsupported executable node type')
