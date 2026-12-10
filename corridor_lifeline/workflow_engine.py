"""Durable bounded workflow coordinator.

SQLite is the explicit temporary demo persistence backend, not PostgreSQL/Celery.
All registered handlers are deterministic and safe to replay after an expired
claim. Durable node results, events and approval decisions share transactions.
"""
import copy
import hashlib
import json
import secrets
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Literal
from pydantic import Field, StrictBool, StrictInt, FiniteFloat, model_validator, field_validator
from .workflow_nodes import Strict, CONFIGS, ConditionConfig, execute_node, registry, resolve, compare
from .workflow_templates import templates

TERMINAL = {'COMPLETED', 'FAILED', 'CANCELLED'}
NODE_TERMINAL = TERMINAL | {'SKIPPED'}

def now():
    return datetime.now(timezone.utc).isoformat()

def dumps(value):
    raw = json.dumps(value, allow_nan=False, separators=(',', ':'))
    if len(raw.encode()) > 2_000_000:
        raise ValueError('Workflow payload exceeds 2 MB')
    return raw

class Position(Strict):
    x: FiniteFloat = 0
    y: FiniteFloat = 0

class Node(Strict):
    id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z][A-Za-z0-9_-]*$')
    type: str
    config: dict = Field(default_factory=dict)
    position: Position = Field(default_factory=Position)
    @model_validator(mode='after')
    def validate_handler(self):
        if self.type not in CONFIGS:
            raise ValueError('Node type is not implemented or enabled')
        self.config = CONFIGS[self.type].model_validate(self.config).model_dump()
        return self

class Edge(Strict):
    source: str
    target: str
    condition: ConditionConfig | None = None

class Trigger(Strict):
    type: Literal['manual', 'event', 'interval'] = 'manual'
    event_type: str | None = Field(default=None, min_length=1, max_length=100, pattern=r'^[a-z][a-z0-9_.-]+$')
    interval_seconds: StrictInt | None = Field(default=None, ge=60, le=2_592_000)
    inputs: dict = Field(default_factory=dict)
    @model_validator(mode='after')
    def valid(self):
        if self.type == 'event' and not self.event_type:
            raise ValueError('Event trigger requires event_type')
        if self.type == 'interval' and self.interval_seconds is None:
            raise ValueError('Interval trigger requires interval_seconds')
        if self.type != 'interval' and self.interval_seconds is not None:
            raise ValueError('Interval is only valid for interval triggers')
        if self.type != 'event' and self.event_type is not None:
            raise ValueError('Event type is only valid for event triggers')
        return self

class Definition(Strict):
    workflow_id: str | None = Field(default=None, min_length=1, max_length=64)
    version: StrictInt = Field(default=1, ge=1, le=10000)
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default='', max_length=2000)
    organisation_id: Literal['demo'] = 'demo'
    active: StrictBool = False
    nodes: list[Node] = Field(min_length=1, max_length=32)
    edges: list[Edge] = Field(default_factory=list, max_length=96)
    trigger: Trigger = Field(default_factory=Trigger)
    @model_validator(mode='after')
    def graph(self):
        ids = [n.id for n in self.nodes]
        if len(set(ids)) != len(ids):
            raise ValueError('Node IDs must be unique')
        parents = {key: set() for key in ids}
        seen = set()
        for edge in self.edges:
            pair = (edge.source, edge.target)
            if edge.source not in parents or edge.target not in parents or edge.source == edge.target or pair in seen:
                raise ValueError('Invalid or duplicate edge')
            seen.add(pair); parents[edge.target].add(edge.source)
        completed = set()
        while len(completed) < len(ids):
            eligible = [key for key in ids if key not in completed and parents[key] <= completed]
            if not eligible:
                raise ValueError('Workflow graph contains a cycle')
            completed.update(eligible)
        ancestors = {}
        def upstream(key):
            if key not in ancestors:
                ancestors[key] = set(parents[key])
                for parent in parents[key]:
                    ancestors[key].update(upstream(parent))
            return ancestors[key]
        types = {n.id: n.type for n in self.nodes}
        for node in self.nodes:
            if node.type.startswith('analytics.') and not any(types[p] == 'data.assessment_lookup' for p in upstream(node.id)):
                raise ValueError('Analytics requires an upstream saved assessment node')
            if node.type == 'control.condition':
                self._reference(node.config['path'], upstream(node.id))
        for edge in self.edges:
            if edge.condition:
                self._reference(edge.condition.path, upstream(edge.source) | {edge.source})
        Execute.model_validate({'inputs': self.trigger.inputs})
        return self
    @staticmethod
    def _reference(path, allowed):
        if len(path.split('.')) > 8 or path.split('.')[0] not in allowed | {'inputs'}:
            raise ValueError('Condition may reference only upstream outputs or inputs')

class Inputs(Strict):
    assessment_id: str | None = Field(default=None, min_length=1, max_length=128)

class Execute(Strict):
    version: StrictInt | None = Field(default=None, ge=1, le=10000)
    inputs: Inputs = Field(default_factory=Inputs)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

class Approval(Strict):
    decision: Literal['approve', 'reject', 'approved', 'rejected']
    reviewer: str = Field(min_length=1, max_length=160)
    reason: str = Field(min_length=1, max_length=2000)
    @field_validator('reviewer', 'reason')
    @classmethod
    def nonblank(cls, value):
        if not value.strip(): raise ValueError('Reviewer and reason must not be blank')
        return value.strip()

class Event(Strict):
    id: str = Field(min_length=1, max_length=128)
    type: str = Field(min_length=1, max_length=100)
    organisation_id: Literal['demo'] = 'demo'
    inputs: Inputs = Field(default_factory=Inputs)

class WorkflowEngine:
    def __init__(self, service, start_worker=True):
        self.service, self.store = service, service.store
        self.owner = secrets.token_hex(16)
        self.closed = False
        self.lock = threading.RLock()
        self.submitted = set()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='workflow') if start_worker else None
        with self._db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS workflow_versions (
                workflow_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>0),
                status TEXT NOT NULL CHECK(status IN ('DRAFT','PUBLISHED')),
                payload TEXT NOT NULL CHECK(json_valid(payload)), created_at TEXT NOT NULL,
                next_due REAL, PRIMARY KEY(workflow_id,version));
            CREATE TABLE IF NOT EXISTS workflow_executions (
                id TEXT PRIMARY KEY NOT NULL, workflow_id TEXT NOT NULL, version INTEGER NOT NULL,
                idempotency_key TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)),
                FOREIGN KEY(workflow_id,version) REFERENCES workflow_versions(workflow_id,version),
                UNIQUE(workflow_id,version,idempotency_key));
            CREATE TABLE IF NOT EXISTS workflow_node_executions (
                execution_id TEXT NOT NULL REFERENCES workflow_executions(id), node_id TEXT NOT NULL,
                status TEXT NOT NULL, owner TEXT, lease_until REAL, payload TEXT NOT NULL CHECK(json_valid(payload)),
                PRIMARY KEY(execution_id,node_id));
            CREATE TABLE IF NOT EXISTS workflow_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, execution_id TEXT NOT NULL REFERENCES workflow_executions(id),
                payload TEXT NOT NULL CHECK(json_valid(payload)));
            CREATE INDEX IF NOT EXISTS workflow_events_execution ON workflow_events(execution_id,id);
            CREATE TABLE IF NOT EXISTS workflow_artifacts (
                id TEXT PRIMARY KEY NOT NULL, execution_id TEXT NOT NULL REFERENCES workflow_executions(id),
                node_id TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)), UNIQUE(execution_id,node_id));
            CREATE TABLE IF NOT EXISTS workflow_approvals (
                id TEXT PRIMARY KEY NOT NULL, execution_id TEXT NOT NULL REFERENCES workflow_executions(id),
                node_id TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)), UNIQUE(execution_id,node_id));
            CREATE INDEX IF NOT EXISTS workflow_executions_status ON workflow_executions(status);
            ''')
        if self.executor:
            self.run_pending()

    @contextmanager
    def _db(self):
        db = self.store.connect()
        try:
            db.execute('PRAGMA foreign_keys=ON')
            with db:
                yield db
        finally:
            db.close()

    def registry(self): return registry()
    def templates(self): return templates()

    def definitions(self):
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT payload FROM workflow_versions ORDER BY created_at DESC,version DESC LIMIT 200')]

    def create(self, body):
        value = Definition.model_validate(body).model_dump()
        key = value.pop('workflow_id') or secrets.token_hex(16)
        value.update(id=key, workflow_id=key, status='DRAFT', created_at=now())
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT MAX(version) FROM workflow_versions WHERE workflow_id=?', (key,)).fetchone()[0]
            if value['version'] != (previous or 0) + 1:
                raise ValueError('Version must be the next immutable version; create a new version to edit')
            db.execute('INSERT INTO workflow_versions VALUES (?,?,?,?,?,NULL)',
                       (key, value['version'], 'DRAFT', dumps(value), value['created_at']))
        return value

    def publish(self, workflow_id):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM workflow_versions WHERE workflow_id=? ORDER BY version DESC LIMIT 1', (workflow_id,)).fetchone()
            if not row: raise ValueError('Workflow not found')
            value = json.loads(row[0])
            if value['status'] == 'PUBLISHED': return value
            value.update(status='PUBLISHED', published_at=now())
            db.execute('UPDATE workflow_versions SET next_due=NULL WHERE workflow_id=?', (workflow_id,))
            trigger = value['trigger']
            if trigger['type']=='interval' and value['active'] and any(n['type']=='data.assessment_lookup' for n in value['nodes']):
                assessment_id=trigger['inputs'].get('assessment_id')
                if not assessment_id: raise ValueError('Active interval requires a saved assessment_id')
                self.store.load(assessment_id)
            due = datetime.now(timezone.utc).timestamp() + trigger['interval_seconds'] if trigger['type'] == 'interval' and value['active'] else None
            db.execute('UPDATE workflow_versions SET status=?,payload=?,next_due=? WHERE workflow_id=? AND version=?',
                       ('PUBLISHED', dumps(value), due, workflow_id, value['version']))
        return value

    def _version(self, db, workflow_id, version=None):
        row = db.execute("SELECT payload FROM workflow_versions WHERE workflow_id=? AND status='PUBLISHED' AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1", (workflow_id,version,version)).fetchone()
        if not row: raise ValueError('Published workflow not found')
        return json.loads(row[0])

    def _event(self, db, execution, kind, status, node_id=None, message=''):
        value = {'at': now(), 'type': kind, 'status': status, 'node_id': node_id, 'message': message}
        db.execute('INSERT INTO workflow_events(execution_id,payload) VALUES (?,?)', (execution, dumps(value)))

    def _save_execution(self, db, run):
        db.execute('UPDATE workflow_executions SET status=?,payload=? WHERE id=?', (run['status'], dumps(run), run['id']))

    def _enqueue(self, definition, body, trigger_metadata=None):
        value = Execute.model_validate(body)
        if value.version is not None and value.version != definition['version']:
            raise ValueError('Execution version does not match published definition')
        inputs = value.inputs.model_dump(exclude_none=True)
        if any(n['type']=='data.assessment_lookup' for n in definition['nodes']):
            if not inputs.get('assessment_id'): raise ValueError('assessment_id is required by this workflow')
            self.store.load(inputs['assessment_id'])
        key = value.idempotency_key or secrets.token_hex(16)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if trigger_metadata is not None:
                # Recheck eligibility while holding the same writer transaction
                # used to insert the execution. Publication cannot race enqueue.
                current = db.execute("SELECT version,payload,next_due FROM workflow_versions WHERE workflow_id=? AND status='PUBLISHED' ORDER BY version DESC LIMIT 1", (definition['id'],)).fetchone()
                if not current or current[0] != definition['version'] or not json.loads(current[1])['active']:
                    return None
                if trigger_metadata['type']=='interval':
                    if current[2] != trigger_metadata['scheduled_at']: return None
                    db.execute('UPDATE workflow_versions SET next_due=? WHERE workflow_id=? AND version=?',
                               (datetime.now(timezone.utc).timestamp()+definition['trigger']['interval_seconds'], definition['id'], definition['version']))
            row = db.execute('SELECT id,payload FROM workflow_executions WHERE workflow_id=? AND version=? AND idempotency_key=?',
                             (definition['id'], definition['version'], key)).fetchone()
            if row:
                if json.loads(row[1])['inputs'] != inputs: raise ValueError('Idempotency key already used with different inputs')
                return row[0]
            if db.execute("SELECT COUNT(*) FROM workflow_executions WHERE status IN ('QUEUED','RUNNING')").fetchone()[0] >= 20:
                raise ValueError('Workflow queue is full')
            run = {'id': secrets.token_hex(16), 'workflow_id': definition['id'], 'version': definition['version'],
                   'organisation_id': 'demo', 'status': 'QUEUED', 'created_at': now(), 'started_at': None,
                   'finished_at': None, 'inputs': inputs, 'output': None, 'error': None, 'definition': definition,
                   'idempotency_key': key, 'trigger': trigger_metadata or {'type':'manual'}, 'storage_backend': 'sqlite_demo', 'external_actions': 'none'}
            db.execute('INSERT INTO workflow_executions VALUES (?,?,?,?,?,?)', (run['id'], definition['id'], definition['version'], key, 'QUEUED', dumps(run)))
            for node in definition['nodes']:
                record = {'node_id': node['id'], 'type': node['type'], 'status': 'PENDING', 'attempt': 0,
                          'input': None, 'output': None, 'error': None, 'started_at': None, 'finished_at': None}
                db.execute('INSERT INTO workflow_node_executions VALUES (?,?,?,NULL,NULL,?)', (run['id'], node['id'], 'PENDING', dumps(record)))
            self._event(db, run['id'], 'workflow.queued', 'QUEUED')
        return run['id']

    def execute(self, workflow_id, body):
        if self.closed: raise ValueError('Workflow engine is closed')
        request = Execute.model_validate(body)
        with self._db() as db: definition = self._version(db, workflow_id, request.version)
        key = self._enqueue(definition, body)
        self._submit(key)
        return self.get_execution(key)

    def _submit(self, key):
        with self.lock:
            if not self.executor or self.closed or key in self.submitted: return
            self.submitted.add(key)
            future = self.executor.submit(self._drive_safe, key)
            def finished(_):
                with self.lock: self.submitted.discard(key)
            future.add_done_callback(finished)

    def _drive_safe(self, key):
        try: self._drive(key)
        except sqlite3.Error:
            # Persistence is authoritative. A storage outage leaves the last durable
            # state and expiring deterministic claim for a later backend tick.
            return

    def _drive(self, key):
        for _ in range(66):
            if self.closed: return
            with self._db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT payload FROM workflow_executions WHERE id=?', (key,)).fetchone()
                if not row: return
                run = json.loads(row[0])
                if run['status'] in TERMINAL or run['status']=='WAITING_FOR_APPROVAL': return
                rows = list(db.execute('SELECT node_id,status,owner,lease_until,payload FROM workflow_node_executions WHERE execution_id=?', (key,)))
                records = {r[0]: json.loads(r[4]) for r in rows}
                timestamp = datetime.now(timezone.utc).timestamp()
                active = [r for r in rows if r[1]=='RUNNING' and (r[3] or 0)>timestamp]
                if active: return
                for r in rows:
                    if r[1]=='RUNNING':
                        records[r[0]]['status']='PENDING'
                        db.execute("UPDATE workflow_node_executions SET status='PENDING',owner=NULL,lease_until=NULL,payload=? WHERE execution_id=? AND node_id=?", (dumps(records[r[0]]),key,r[0]))
                        self._event(db,key,'node.recovered','PENDING',r[0], 'Expired deterministic claim recovered; no external tool is supported.')
                if run['started_at'] is None:
                    run['started_at']=now(); self._event(db,key,'workflow.started','RUNNING')
                run['status']='RUNNING'
                definition=run['definition']; outputs={k:r['output'] for k,r in records.items() if r['status']=='COMPLETED'}
                selected=None
                for node in definition['nodes']:
                    record=records[node['id']]
                    if record['status']!='PENDING': continue
                    edges=[e for e in definition['edges'] if e['target']==node['id']]
                    if not all(records[e['source']]['status'] in NODE_TERMINAL for e in edges): continue
                    accepted=[]
                    try:
                        for edge in edges:
                            passed=records[edge['source']]['status']=='COMPLETED'
                            if passed and edge.get('condition'):
                                c=edge['condition']; passed=compare(resolve({'inputs':run['inputs'],**outputs},c['path']),c['operator'],c['value'])
                            accepted.append(passed)
                    except ValueError:
                        self._fail(db,run,record,'Condition input is unavailable or incompatible'); return
                    # Join requires all incoming edges; ordinary merge accepts any.
                    skip=bool(edges) and (not all(accepted) if node['type']=='control.join' else not any(accepted))
                    if skip:
                        record.update(status='SKIPPED',finished_at=now())
                        db.execute("UPDATE workflow_node_executions SET status='SKIPPED',payload=? WHERE execution_id=? AND node_id=?",(dumps(record),key,node['id']))
                        self._event(db,key,'node.skipped','SKIPPED',node['id']); selected='skip'; break
                    record.update(status='RUNNING',attempt=record['attempt']+1,started_at=now(),input={'inputs':run['inputs'],'upstream_outputs':outputs})
                    if node['type']=='control.human_approval':
                        record['status']='WAITING_FOR_APPROVAL'; run['status']='WAITING_FOR_APPROVAL'
                        approval={'id':secrets.token_hex(16),'node_id':node['id'],'status':'pending','reviewer':None,'reason':None,'decided_at':None,
                                  'requested_action':node['config']['requested_action'],'evidence':copy.deepcopy(outputs),'external_execution':'none'}
                        db.execute('INSERT INTO workflow_approvals VALUES (?,?,?,?)',(approval['id'],key,node['id'],dumps(approval)))
                        db.execute("UPDATE workflow_node_executions SET status='WAITING_FOR_APPROVAL',payload=? WHERE execution_id=? AND node_id=?",(dumps(record),key,node['id']))
                        self._event(db,key,'approval.requested','WAITING_FOR_APPROVAL',node['id']); self._save_execution(db,run); return
                    db.execute("UPDATE workflow_node_executions SET status='RUNNING',owner=?,lease_until=?,payload=? WHERE execution_id=? AND node_id=?",(self.owner,timestamp+60,dumps(record),key,node['id']))
                    self._event(db,key,'node.started','RUNNING',node['id']); selected=(node,record,outputs); break
                self._save_execution(db,run)
                if selected is None:
                    if all(r['status'] in NODE_TERMINAL for r in records.values()):
                        run.update(status='COMPLETED',finished_at=now(),output=outputs); self._save_execution(db,run); self._event(db,key,'workflow.completed','COMPLETED')
                    return
            if selected=='skip': continue
            node,record,outputs=selected
            try:
                result=execute_node(node['type'],node['config'],run['inputs'],copy.deepcopy(outputs),self.service)
                dumps(result)
                error=None
            except Exception:
                result=None; error='Registered deterministic handler failed; inspect saved inputs and upstream results.'
            with self._db() as db:
                db.execute('BEGIN IMMEDIATE')
                current=db.execute('SELECT payload FROM workflow_executions WHERE id=?',(key,)).fetchone()
                run=json.loads(current[0])
                claim=db.execute('SELECT status,owner FROM workflow_node_executions WHERE execution_id=? AND node_id=?',(key,node['id'])).fetchone()
                if run['status'] in TERMINAL or claim != ('RUNNING',self.owner): return
                if error:
                    self._fail(db,run,record,error); return
                record.update(status='COMPLETED',finished_at=now(),output=result)
                db.execute("UPDATE workflow_node_executions SET status='COMPLETED',owner=NULL,lease_until=NULL,payload=? WHERE execution_id=? AND node_id=?",(dumps(record),key,node['id']))
                if node['type']=='output.json_artifact':
                    artifact={'id':secrets.token_hex(16),'node_id':node['id'],'type':'application/json','payload':result}
                    db.execute('INSERT INTO workflow_artifacts VALUES (?,?,?,?)',(artifact['id'],key,node['id'],dumps(artifact)))
                self._event(db,key,'node.completed','COMPLETED',node['id'])

    def _fail(self,db,run,record,message):
        record.update(status='FAILED',error=message,finished_at=now())
        db.execute("UPDATE workflow_node_executions SET status='FAILED',owner=NULL,lease_until=NULL,payload=? WHERE execution_id=? AND node_id=?",(dumps(record),run['id'],record['node_id']))
        run.update(status='FAILED',finished_at=now(),error=message); self._save_execution(db,run)
        self._event(db,run['id'],'node.failed','FAILED',record['node_id'],message)
        self._event(db,run['id'],'workflow.failed','FAILED',message=message)

    def executions(self):
        with self._db() as db: ids=[r[0] for r in db.execute('SELECT id FROM workflow_executions ORDER BY rowid DESC LIMIT 100')]
        return [self.get_execution(key) for key in ids]

    def get_execution(self,key):
        with self._db() as db:
            row=db.execute('SELECT payload FROM workflow_executions WHERE id=?',(key,)).fetchone()
            if not row: raise ValueError('Execution not found')
            run=json.loads(row[0])
            for table,field in [('workflow_node_executions','nodes'),('workflow_artifacts','artifacts'),('workflow_approvals','approvals')]:
                run[field]=[json.loads(r[0]) for r in db.execute(f'SELECT payload FROM {table} WHERE execution_id=? ORDER BY rowid',(key,))]
            run['events']=self._events(db,key,0)
            return run

    def _events(self,db,key,after):
        return [dict(json.loads(raw),id=seq) for seq,raw in db.execute('SELECT id,payload FROM workflow_events WHERE execution_id=? AND id>? ORDER BY id LIMIT 1000',(key,after))]

    def events(self,key,after=0):
        if type(after) is not int or not 0 <= after <= 2**63-1: raise ValueError('after must be an event ID from 0 through 2**63-1')
        with self._db() as db:
            if not db.execute('SELECT 1 FROM workflow_executions WHERE id=?',(key,)).fetchone(): raise ValueError('Execution not found')
            return self._events(db,key,after)

    def approve(self,key,body):
        value=Approval.model_validate(body).model_dump()
        value['decision']={'approve':'approved','reject':'rejected'}.get(value['decision'],value['decision'])
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT payload FROM workflow_executions WHERE id=?',(key,)).fetchone()
            if not row: raise ValueError('Execution not found')
            run=json.loads(row[0])
            pending=db.execute('SELECT id,node_id,payload FROM workflow_approvals WHERE execution_id=? ORDER BY rowid DESC LIMIT 1',(key,)).fetchone()
            if not pending: raise ValueError('No approval is requested')
            approval=json.loads(pending[2])
            if approval['status']!='pending':
                if all(approval.get(k)==v for k,v in value.items()): return self.get_execution(key)
                raise ValueError('Approval decision is immutable')
            if run['status']!='WAITING_FOR_APPROVAL': raise ValueError('Execution is not awaiting approval')
            approval.update(value, status=value['decision'],decided_at=now())
            db.execute('UPDATE workflow_approvals SET payload=? WHERE id=?',(dumps(approval),pending[0]))
            record=json.loads(db.execute('SELECT payload FROM workflow_node_executions WHERE execution_id=? AND node_id=?',(key,pending[1])).fetchone()[0])
            record.update(status='COMPLETED' if value['decision']=='approved' else 'CANCELLED',finished_at=now(),output={'decision':value['decision'],'approval_id':pending[0],'external_action_executed':False})
            db.execute('UPDATE workflow_node_executions SET status=?,payload=? WHERE execution_id=? AND node_id=?',(record['status'],dumps(record),key,pending[1]))
            run['status']='QUEUED' if value['decision']=='approved' else 'CANCELLED'
            if run['status']=='CANCELLED':
                run['finished_at']=now()
                for nid,raw in db.execute("SELECT node_id,payload FROM workflow_node_executions WHERE execution_id=? AND status='PENDING'",(key,)).fetchall():
                    pending_node=json.loads(raw); pending_node.update(status='CANCELLED',finished_at=now())
                    db.execute("UPDATE workflow_node_executions SET status='CANCELLED',payload=? WHERE execution_id=? AND node_id=?",(dumps(pending_node),key,nid))
            self._save_execution(db,run); self._event(db,key,'approval.decided',run['status'],pending[1])
        self._submit(key)
        return self.get_execution(key)

    def cancel(self,key):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT payload FROM workflow_executions WHERE id=?',(key,)).fetchone()
            if not row: raise ValueError('Execution not found')
            run=json.loads(row[0])
            if run['status'] not in TERMINAL:
                run.update(status='CANCELLED',finished_at=now()); self._save_execution(db,run)
                for node,raw in db.execute("SELECT node_id,payload FROM workflow_node_executions WHERE execution_id=? AND status NOT IN ('COMPLETED','SKIPPED','FAILED','CANCELLED')",(key,)).fetchall():
                    record=json.loads(raw); record.update(status='CANCELLED',finished_at=now())
                    db.execute("UPDATE workflow_node_executions SET status='CANCELLED',owner=NULL,lease_until=NULL,payload=? WHERE execution_id=? AND node_id=?",(dumps(record),key,node))
                for aid,raw in db.execute('SELECT id,payload FROM workflow_approvals WHERE execution_id=?',(key,)).fetchall():
                    record=json.loads(raw)
                    if record['status']=='pending':
                        record.update(status='cancelled',decided_at=now()); db.execute('UPDATE workflow_approvals SET payload=? WHERE id=?',(dumps(record),aid))
                self._event(db,key,'workflow.cancelled','CANCELLED')
        return self.get_execution(key)

    def run_pending(self):
        if self.closed: return []
        with self._db() as db:
            keys=[r[0] for r in db.execute("SELECT id FROM workflow_executions WHERE status IN ('QUEUED','RUNNING') ORDER BY rowid LIMIT 20")]
        for key in keys:
            if self.executor: self._submit(key)
            else: self._drive_safe(key)
        return keys

    def run_due(self):
        if self.closed: return []
        timestamp=datetime.now(timezone.utc).timestamp(); fired=[]
        with self._db() as db:
            rows=list(db.execute("SELECT payload,next_due FROM workflow_versions WHERE status='PUBLISHED' AND next_due<=? AND version=(SELECT MAX(v.version) FROM workflow_versions v WHERE v.workflow_id=workflow_versions.workflow_id AND v.status='PUBLISHED') ORDER BY next_due LIMIT 20",(timestamp,)))
        for raw,due in rows:
            definition=json.loads(raw)
            if not definition['active']: continue
            key=self._enqueue(definition,{'inputs':definition['trigger']['inputs'],'idempotency_key':f'interval:{due}'}, {'type':'interval','scheduled_at':due})
            if key is not None:
                self._submit(key); fired.append(key)
        return fired

    def trigger(self,event):
        event=Event.model_validate(event); fired=[]
        definitions = self.definitions()
        latest = {}
        for definition in definitions:
            if definition['status']=='PUBLISHED': latest[definition['id']] = max(latest.get(definition['id'], 0), definition['version'])
        for definition in definitions:
            if definition['version'] != latest.get(definition['id']): continue
            t=definition['trigger']
            if definition['status']=='PUBLISHED' and definition['active'] and t['type']=='event' and t['event_type']==event.type:
                inputs={**t['inputs'],**event.inputs.model_dump(exclude_none=True)}
                key=self._enqueue(definition,{'inputs':inputs,'idempotency_key':'event:'+hashlib.sha256(event.id.encode()).hexdigest()}, {'type':'event','event_id':event.id,'event_type':event.type})
                if key is not None:
                    self._submit(key); fired.append(key)
        return fired

    def close(self):
        with self.lock: self.closed=True
        if self.executor: self.executor.shutdown(wait=True,cancel_futures=True)
