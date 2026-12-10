"""Worker process mechanics only; engine integration is separately verified."""
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.workflow_worker import run_worker, worker_lock


class WorkerHarnessTests(unittest.TestCase):
    def test_once_initializes_only_narrow_context_and_closes(self):
        events=[]
        class Engine:
            def __init__(self, service, start_worker):
                self.service=service;events.append(('init',start_worker))
                self_test.assertFalse(hasattr(service,'jobs'))
                self_test.assertFalse(hasattr(service,'monitor'))
            def run_due(self):events.append('due')
            def run_pending(self):events.append('pending')
            def close(self):events.append('close')
        self_test=self
        with tempfile.TemporaryDirectory()as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden')):
            self.assertEqual(run_worker(tmp,once=True,engine_factory=Engine),0)
            self.assertEqual(events,[('init',False),'due','pending','close'])
            heartbeat=json.loads((Path(tmp)/'workflow-worker-status.json').read_text())
            self.assertEqual(heartbeat['status'],'stopped')
            self.assertIsNotNone(heartbeat['last_successful_tick_at'])
    def test_tick_failure_then_recovery_and_requested_stop_without_browser(self):
        stop=threading.Event();events=[]
        class Engine:
            def __init__(self,*args,**kwargs):pass
            def run_due(self):
                events.append('due')
                if events.count('due')==1:raise OSError('private-storage-details')
            def run_pending(self):events.append('pending');stop.set()
            def close(self):events.append('close')
        with tempfile.TemporaryDirectory()as tmp,patch('builtins.print')as output:
            self.assertEqual(run_worker(tmp,.05,stop_event=stop,engine_factory=Engine),0)
            self.assertEqual(events,['due','due','pending','close'])
            self.assertNotIn('private-storage-details',str(output.call_args_list))
    def test_singleton_lock_and_release(self):
        with tempfile.TemporaryDirectory()as tmp:
            with worker_lock(tmp):
                with self.assertRaises(ValueError):
                    with worker_lock(tmp):pass
            with worker_lock(tmp):pass
    def test_invalid_poll_intervals_rejected_before_engine(self):
        for value in (True,0,-1,float('nan'),float('inf'),100):
            with self.assertRaises(ValueError):run_worker('unused',value,engine_factory=lambda *_a,**_k:self.fail('must not initialize'))


if __name__=='__main__':
    with Path('artifacts/workflow-build/review/worker-harness.log').open('w')as log:
        result=unittest.TextTestRunner(stream=log,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(WorkerHarnessTests))
    out={'tests_run':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'success':result.wasSuccessful(),'scope':'Worker harness uses an explicit injected engine; not actual DAG integration.'}
    Path('artifacts/workflow-build/review/worker-harness-results.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out));sys.exit(not result.wasSuccessful())
