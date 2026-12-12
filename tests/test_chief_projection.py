"""Independent read-only Office projection checks over durable fixture states."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_view import projection


class ChiefProjectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.engine = ChiefOfStaff(Path(self.directory.name) / 'ledger.sqlite3')
        self.service = SimpleNamespace(_chief=self.engine)

    def tearDown(self):
        self.engine.close()
        self.directory.cleanup()

    def mutate(self, identity, update):
        with self.engine._db(True) as db:
            case = self.engine._load(db, identity)
            update(case)
            self.engine._save(db, case)

    def test_old_running_case_is_not_hidden_behind_five_newer_cases(self):
        older = self.engine.create('Offline older active investigation', roles=['sentinel'])
        future = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()

        def running(case):
            case['state'] = 'running'
            case['tasks'][0].update(state='running', owner=self.engine.owner, lease_until=future)

        self.mutate(older['id'], running)
        for _ in range(5):
            self.engine.create('Offline newer queued investigation', roles=['sentinel'])
        sentinel = next(row for row in projection(self.service)['roles'] if row['id'] == 'sentinel')
        self.assertEqual(sentinel['status'], 'working')
        self.assertEqual(sentinel['case_id'], older['id'])

    def test_expired_task_does_not_animate_and_projection_does_not_mutate(self):
        case = self.engine.create('Offline expired task investigation', roles=['sentinel'])

        def expired(value):
            value['state'] = 'running'
            value['tasks'][0].update(state='running', owner='lost', lease_until='2020-01-01T00:00:00+00:00')

        self.mutate(case['id'], expired)
        before = self.engine.get(case['id'])
        sentinel = next(row for row in projection(self.service)['roles'] if row['id'] == 'sentinel')
        self.assertNotIn(sentinel['status'], ('working', 'running', 'under_review'))
        self.assertEqual(before, self.engine.get(case['id']))

    def test_chief_review_phase_is_visible(self):
        case = self.engine.create('Offline pending Chief review', roles=['sentinel'])
        self.mutate(case['id'], lambda value: value.update(state='under_review'))
        chief = next(row for row in projection(self.service)['roles'] if row['id'] == 'chief-of-staff')
        self.assertIn(chief['status'], ('under_review', 'queued', 'working'))
        self.assertEqual(chief['case_id'], case['id'])

    def test_projection_does_not_initialize_an_engine(self):
        class LazyService:
            def __init__(self):
                self._chief = None

            @property
            def chief(self):
                raise AssertionError('Read initialized an engine')

        self.assertEqual(projection(LazyService())['worker']['state'], 'not_started')

    def test_old_semantic_answer_does_not_outlive_new_blocked_sentinel_task(self):
        from corridor_lifeline.chief_view import public_case
        case = self.engine.create('Offline original founder question', roles=['sentinel'])
        case['tasks'][0]['output'] = {'artifacts': {'chief_review': {'brief_answer': {
            'question': case['brief'], 'status': 'answered'}}}}
        case['tasks'].append({'role': 'sentinel', 'revision': 1, 'state': 'needs_human_input',
                              'output': {'status': 'needs_human_input', 'artifacts': {}}})
        view = public_case(case)
        self.assertNotIn('original_question_status', view['brief_coverage'])
        self.assertEqual(view['brief_coverage']['mode'], 'bounded_source_and_scenario_review')

    def test_input_refresh_marks_previous_semantic_coverage_as_historical(self):
        from corridor_lifeline.chief_view import public_case
        case = self.engine.create('Offline original founder question', roles=['sentinel'])
        case['context']['review_origin'] = 'human_requested_followup'
        case['tasks'][0]['output'] = {'artifacts': {'chief_review': {'brief_answer': {
            'question': case['brief'], 'status': 'answered'}}}}
        self.assertNotIn('original_question_status', public_case(case)['brief_coverage'])
