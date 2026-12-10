"""Offline workflows use real SQLite and authoritative existing calculators."""
import copy
import json
import socket
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pydantic import ValidationError
from corridor_lifeline.mining import demo_scenario
from corridor_lifeline.mining_server import Store
from corridor_lifeline.workflow_engine import WorkflowEngine

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.service=SimpleNamespace(store=Store(Path(self.tmp.name)/'state.db'))
        self.engine=WorkflowEngine(self.service,start_worker=False)
        self.assessment=self.service.store.save(demo_scenario()); self.inputs={'assessment_id':self.assessment['assessment_id']}
        self.net=patch.object(socket.socket,'connect',side_effect=AssertionError('Offline test')); self.net.start()
    def tearDown(self):
        self.engine.close(); self.net.stop(); self.tmp.cleanup()
    def definition(self,**changes):
        value=self.engine.templates()[0]['definition']; value.update(changes); return value
    def published(self,**changes):
        value=self.engine.create(self.definition(**changes)); return self.engine.publish(value['id'])
    def launch(self,definition=None,key='stable'):
        definition=definition or self.published()
        run=self.engine.execute(definition['id'],{'inputs':self.inputs,'idempotency_key':key})
        self.engine.run_pending(); return self.engine.get_execution(run['id'])
    def test_real_calculations_pause_approval_and_artifact_restart(self):
        run=self.launch(); self.assertEqual(run['status'],'WAITING_FOR_APPROVAL'); self.assertEqual(run['artifacts'],[])
        continuity=next(n['output'] for n in run['nodes'] if n['node_id']=='continuity')
        self.assertEqual(continuity['exposure_aud'],240000); self.assertAlmostEqual(continuity['interruption_hours'],9.6)
        original=copy.deepcopy(run['definition']); self.engine.close(); self.engine=WorkflowEngine(self.service,start_worker=False)
        self.assertEqual(self.engine.get_execution(run['id'])['definition'],original)
        self.engine.run_pending(); self.assertEqual(self.engine.get_execution(run['id'])['status'],'WAITING_FOR_APPROVAL')
        decision={'decision':'approve','reviewer':'Human','reason':'Synthetic assumptions reviewed'}
        self.engine.approve(run['id'],decision); self.engine.run_pending(); result=self.engine.get_execution(run['id'])
        self.assertEqual(result['status'],'COMPLETED'); self.assertEqual(len(result['artifacts']),1)
        self.assertFalse(result['nodes'][3]['output']['external_action_executed'])
        self.assertEqual(self.engine.approve(run['id'],decision)['status'],'COMPLETED')
        with self.assertRaises(ValueError): self.engine.approve(run['id'],dict(decision,decision='reject'))
        json.dumps(result,allow_nan=False)
        self.assertEqual([e['id'] for e in result['events']],sorted(set(e['id'] for e in result['events'])))
        self.assertEqual(self.engine.events(run['id'],result['events'][-1]['id']),[])
    def test_definition_strict_invalid_cycle_contract_and_org(self):
        for value in [self.definition(organisation_id='customer'),self.definition(nodes=[{'id':'shell','type':'shell.execute'}]),
                      self.definition(edges=[{'source':'report','target':'assessment'},{'source':'assessment','target':'report'}]),
                      self.definition(nodes=[{'id':'calc','type':'analytics.resource_continuity'}],edges=[]),
                      self.definition(secret='never')]:
            with self.subTest(value=value),self.assertRaises(ValidationError):self.engine.create(value)
        for config in [{'path':'__import__(x)','value':1},{'path':'report.foo','value':1}]:
            with self.assertRaises(ValidationError): self.engine.create(self.definition(nodes=[{'id':'condition','type':'control.condition','config':config}],edges=[]))
    def test_versions_immutable_and_input_idempotency(self):
        definition=self.published(); run=self.launch(definition)
        again=self.engine.execute(definition['id'],{'inputs':self.inputs,'idempotency_key':'stable'})
        self.assertEqual(again['id'],run['id']); self.assertEqual(len(self.engine.executions()),1)
        with self.assertRaises(ValueError):self.engine.create(self.definition(workflow_id=definition['id']))
        newer=self.engine.create(self.definition(workflow_id=definition['id'],version=2,name='Revision'))
        self.engine.publish(newer['id']); self.assertEqual(self.engine.get_execution(run['id'])['definition']['name'],definition['name'])
        self.assertEqual(len(self.engine.definitions()),2)
        alternative=self.service.store.save(dict(demo_scenario(),title='Another'))
        # Same immutable version / key with changed input fails, rather than returning unrelated data.
        with self.assertRaises(ValueError):self.engine._enqueue(definition,{'inputs':{'assessment_id':alternative['assessment_id']},'idempotency_key':'stable'})
    def test_cancellation_and_rejection_no_artifact(self):
        for action in ('cancel','reject'):
            run=self.launch(key=action)
            if action=='cancel':self.engine.cancel(run['id'])
            else:self.engine.approve(run['id'],{'decision':'reject','reviewer':'Human','reason':'Needs verification'})
            self.engine.run_pending(); result=self.engine.get_execution(run['id'])
            self.assertEqual(result['status'],'CANCELLED'); self.assertEqual(result['artifacts'],[])
            with self.assertRaises(ValueError):self.engine.approve(run['id'],{'decision':'approve','reviewer':'Human','reason':'Later'})
    def test_failure_sanitized_and_transaction_event_consistency(self):
        definition=self.published(); run=self.engine.execute(definition['id'],{'inputs':self.inputs})
        with patch('corridor_lifeline.workflow_engine.execute_node',side_effect=RuntimeError('secret provider key')): self.engine.run_pending()
        result=self.engine.get_execution(run['id']); self.assertEqual(result['status'],'FAILED')
        self.assertNotIn('secret provider',json.dumps(result)); self.assertEqual(result['events'][-1]['type'],'workflow.failed')
        with self.service.store.connect() as db:self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_restart_claim_recovery_and_live_claim_not_stolen(self):
        definition=self.published(); run=self.engine.execute(definition['id'],{'inputs':self.inputs})
        with self.service.store.connect() as db:
            raw=db.execute('SELECT payload FROM workflow_node_executions WHERE execution_id=? AND node_id=?',(run['id'],'assessment')).fetchone()[0]
            payload=json.loads(raw);payload.update(status='RUNNING',attempt=1)
            db.execute("UPDATE workflow_node_executions SET status='RUNNING',owner='other',lease_until=99999999999,payload=? WHERE execution_id=? AND node_id='assessment'",(json.dumps(payload),run['id']))
        self.engine.run_pending();self.assertEqual(self.engine.get_execution(run['id'])['nodes'][0]['attempt'],1)
        with self.service.store.connect() as db:db.execute('UPDATE workflow_node_executions SET lease_until=0 WHERE execution_id=?',(run['id'],))
        self.engine.close();self.engine=WorkflowEngine(self.service,start_worker=False);self.engine.run_pending()
        result=self.engine.get_execution(run['id']);self.assertEqual(result['status'],'WAITING_FOR_APPROVAL')
        self.assertTrue(any(e['type']=='node.recovered' for e in result['events'])); self.assertEqual(result['nodes'][0]['attempt'],2)
    def test_condition_skip_and_join(self):
        value={'name':'Branch','nodes':[{'id':'test','type':'control.condition','config':{'path':'inputs.assessment_id','value':'different'}},
             {'id':'yes','type':'control.join'},{'id':'no','type':'control.join'},{'id':'join','type':'control.join'}],
             'edges':[{'source':'test','target':'yes','condition':{'path':'test.matched','value':True}},
                      {'source':'test','target':'no','condition':{'path':'test.matched','value':False}},
                      {'source':'yes','target':'join'},{'source':'no','target':'join'}]}
        definition=self.engine.publish(self.engine.create(value)['id']);run=self.launch(definition)
        self.assertEqual(run['status'],'COMPLETED');states={n['node_id']:n['status'] for n in run['nodes']}
        self.assertEqual(states,{'test':'COMPLETED','yes':'SKIPPED','no':'COMPLETED','join':'SKIPPED'})
    def test_event_interval_dedupe_and_inactive_default(self):
        definition=self.published(trigger={'type':'event','event_type':'inventory.updated','inputs':self.inputs})
        self.assertEqual(self.engine.trigger({'id':'e1','type':'inventory.updated'}),[])
        active=self.engine.create(self.definition(workflow_id=definition['id'],version=2,active=True,trigger={'type':'event','event_type':'inventory.updated','inputs':self.inputs}))
        self.engine.publish(active['id']);event={'id':'e1','type':'inventory.updated'}
        self.assertEqual(self.engine.trigger(event),self.engine.trigger(event));self.assertEqual(len(self.engine.executions()),1)
        with self.assertRaises(ValidationError):self.engine.trigger(dict(event,organisation_id='customer'))
        interval=self.published(active=True,trigger={'type':'interval','interval_seconds':60,'inputs':self.inputs})
        self.assertEqual(self.engine.run_due(),[])
        with self.service.store.connect() as db:db.execute('UPDATE workflow_versions SET next_due=0 WHERE workflow_id=?',(interval['id'],))
        self.assertEqual(len(self.engine.run_due()),1);self.assertEqual(self.engine.run_due(),[])
    def test_two_engines_claim_single_actual_handler(self):
        definition=self.published();run=self.engine.execute(definition['id'],{'inputs':self.inputs})
        other=WorkflowEngine(self.service,start_worker=False);entered=threading.Event();release=threading.Event()
        from corridor_lifeline.workflow_engine import execute_node
        calls=[]
        def handler(*args):
            calls.append(args[0])
            if len(calls)==1:entered.set();release.wait(2)
            return execute_node(*args)
        with patch('corridor_lifeline.workflow_engine.execute_node',side_effect=handler):
            t=threading.Thread(target=self.engine.run_pending);t.start();self.assertTrue(entered.wait(2))
            other.run_pending();self.assertEqual(calls,['data.assessment_lookup']);release.set();t.join(3)
        other.close();self.assertEqual(calls.count('data.assessment_lookup'),1)
    def test_publication_retirement_and_explicit_historical_version(self):
        definition=self.published(active=True,trigger={'type':'interval','interval_seconds':60,'inputs':self.inputs})
        newer=self.engine.create(self.definition(workflow_id=definition['id'],version=2,active=False))
        self.engine.publish(newer['id'])
        with self.service.store.connect() as db:
            self.assertIsNone(db.execute('SELECT next_due FROM workflow_versions WHERE workflow_id=? AND version=1',(definition['id'],)).fetchone()[0])
        run=self.engine.execute(definition['id'],{'version':1,'inputs':self.inputs})
        self.assertEqual(run['version'],1);self.assertEqual(run['definition']['trigger']['type'],'interval')
        with self.assertRaises(ValueError):self.published(active=True,trigger={'type':'interval','interval_seconds':60})
        event1=self.published(active=True,trigger={'type':'event','event_type':'record.updated','inputs':self.inputs})
        self.engine.create(self.definition(workflow_id=event1['id'],version=2,active=False));self.engine.publish(event1['id'])
        self.assertEqual(self.engine.trigger({'id':'old-event','type':'record.updated'}),[])
    def test_approval_nonblank_and_cancel_during_claim(self):
        run=self.launch()
        for field in ('reviewer','reason'):
            with self.assertRaises(ValidationError):self.engine.approve(run['id'],dict({'decision':'approve','reviewer':'Human','reason':'Reviewed'},**{field:'  '}))
        self.engine.cancel(run['id'])
        second=self.engine.execute(run['workflow_id'],{'inputs':self.inputs})
        from corridor_lifeline.workflow_engine import execute_node
        def handler(*args):
            self.engine.cancel(second['id']);return execute_node(*args)
        with patch('corridor_lifeline.workflow_engine.execute_node',side_effect=handler):self.engine.run_pending()
        result=self.engine.get_execution(second['id']);self.assertEqual(result['status'],'CANCELLED')
        self.assertFalse(any(n['status']=='COMPLETED' for n in result['nodes']))
    def test_node_completion_event_failure_rolls_back_result_for_recovery(self):
        definition=self.published();run=self.engine.execute(definition['id'],{'inputs':self.inputs})
        event=self.engine._event
        def failed(db,key,kind,*args,**kwargs):
            if kind=='node.completed':raise sqlite3.OperationalError('injected storage fault')
            return event(db,key,kind,*args,**kwargs)
        with patch.object(self.engine,'_event',side_effect=failed):self.engine.run_pending()
        result=self.engine.get_execution(run['id']);self.assertEqual(result['nodes'][0]['status'],'RUNNING')
        self.assertIsNone(result['nodes'][0]['output'])
        with self.service.store.connect() as db:db.execute('UPDATE workflow_node_executions SET lease_until=0 WHERE execution_id=?',(run['id'],))
        self.engine.run_pending();self.assertEqual(self.engine.get_execution(run['id'])['status'],'WAITING_FOR_APPROVAL')
    def test_queue_bound_and_unknown_execution(self):
        definition=self.published()
        for i in range(20):self.engine.execute(definition['id'],{'inputs':self.inputs,'idempotency_key':str(i)})
        with self.assertRaises(ValueError):self.engine.execute(definition['id'],{'inputs':self.inputs})
        self.assertEqual(len(self.engine.executions()),20)
        with self.assertRaises(ValueError):self.engine.get_execution('missing')
    def test_trigger_publication_race_checked_in_enqueue_transaction(self):
        for trigger in ({'type':'event','event_type':'inventory.updated','inputs':self.inputs},
                        {'type':'interval','interval_seconds':60,'inputs':self.inputs}):
            definition=self.published(active=True,trigger=trigger)
            if trigger['type']=='interval':
                with self.service.store.connect() as db:db.execute('UPDATE workflow_versions SET next_due=0 WHERE workflow_id=?',(definition['id'],))
            enqueue=self.engine._enqueue
            def publish_then_enqueue(*args,**kwargs):
                self.engine.create(self.definition(workflow_id=definition['id'],version=2,active=False))
                self.engine.publish(definition['id'])
                return enqueue(*args,**kwargs)
            before=len(self.engine.executions())
            with patch.object(self.engine,'_enqueue',side_effect=publish_then_enqueue):
                actual=self.engine.trigger({'id':'race','type':'inventory.updated'}) if trigger['type']=='event' else self.engine.run_due()
            self.assertEqual(actual,[]);self.assertEqual(len(self.engine.executions()),before)
    def test_event_cursor_bound_and_event_id_full_length(self):
        definition=self.published(active=True,trigger={'type':'event','event_type':'inventory.updated','inputs':self.inputs})
        ids=self.engine.trigger({'id':'e'*128,'type':'inventory.updated'});self.assertEqual(len(ids),1)
        self.assertEqual(self.engine.get_execution(ids[0])['trigger']['event_id'],'e'*128)
        for cursor in (True,-1,2**63):
            with self.assertRaises(ValueError):self.engine.events(ids[0],cursor)
        self.assertEqual(self.engine.events(ids[0],2**63-1),[])
