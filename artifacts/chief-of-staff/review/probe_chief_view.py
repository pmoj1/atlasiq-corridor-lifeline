"""Independent no-network projection probes against current/expired durable task states."""
import sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_view import projection
class ProjectionIndependent(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.engine=ChiefOfStaff(Path(self.tmp.name)/'db');self.service=SimpleNamespace(_chief=self.engine)
 def tearDown(self):self.engine.close();self.tmp.cleanup()
 def mutate(self,identity,fn):
  with self.engine._db(True) as db:c=self.engine._load(db,identity);fn(c);self.engine._save(db,c)
 def test_oldest_running_case_not_hidden_behind_five_newer_cases(self):
  old=self.engine.create('Offline old active investigation',roles=['sentinel']);future=(datetime.now(timezone.utc)+timedelta(seconds=60)).isoformat()
  def running(c):c['state']='running';c['tasks'][0].update(state='running',owner=self.engine.owner,lease_until=future)
  self.mutate(old['id'],running)
  for _ in range(5):self.engine.create('Offline newer queued investigation',roles=['sentinel'])
  sentinel=next(r for r in projection(self.service)['roles'] if r['id']=='sentinel')
  self.assertEqual(sentinel['status'],'working');self.assertEqual(sentinel['case_id'],old['id'])
 def test_expired_task_is_not_working_in_read_only_projection(self):
  case=self.engine.create('Offline expired task investigation',roles=['sentinel'])
  def expired(c):c['state']='running';c['tasks'][0].update(state='running',owner='lost',lease_until='2020-01-01T00:00:00+00:00')
  self.mutate(case['id'],expired);before=self.engine.get(case['id'])
  sentinel=next(r for r in projection(self.service)['roles'] if r['id']=='sentinel')
  self.assertNotIn(sentinel['status'],('working','running','under_review'));self.assertEqual(before,self.engine.get(case['id']))
 def test_chief_review_phase_is_exposed(self):
  case=self.engine.create('Offline awaiting Chief review',roles=['sentinel'])
  self.mutate(case['id'],lambda c:c.update(state='under_review'))
  chief=next(r for r in projection(self.service)['roles'] if r['id']=='chief-of-staff')
  self.assertIn(chief['status'],('under_review','queued','working'));self.assertEqual(chief['case_id'],case['id'])
 def test_read_does_not_initialize_engine(self):
  class Lazy:
   def __init__(self):self._chief=None
   @property
   def chief(self):raise AssertionError('Read initialized engine')
  self.assertEqual(projection(Lazy())['worker']['state'],'not_started')
if __name__=='__main__':unittest.main(verbosity=2)
