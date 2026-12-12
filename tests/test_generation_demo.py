"""UI arithmetic demonstration, using the existing disposable API test setup."""
import unittest
from unittest.mock import patch
import test_generation_api as setup
from generation import api


class ArithmeticDemoTests(unittest.TestCase):
    setUp = setup.GenerationReadAPITests.setUp
    get_db = setup.GenerationReadAPITests.get_db
    _restore_overrides = setup.GenerationReadAPITests._restore_overrides
    counts = setup.GenerationReadAPITests.counts

    def fixture(self):
        r = self.client.post('/discovery/fixture', json={})
        self.assertIn(r.status_code, (200, 201), r.text)
        rid = r.json()['id']
        tools = self.client.get(f'/discovery/runs/{rid}/tools').json()['items']
        return rid, next(t['id'] for t in tools if t['name'] == 'add'), next(t['id'] for t in tools if t['name'] == 'echo')

    def path(self, rid, pid):
        return f'/generation/demo/arithmetic/{rid}/{pid}'

    def test_arithmetic_demo_reloads_and_reuses(self):
        rid, pid, _ = self.fixture()
        before = self.counts()
        results = [self.client.post(self.path(rid, pid), json={}) for _ in range(2)]
        for r in results:
            self.assertEqual(r.status_code, 201, r.text)
            self.assertEqual(r.headers['cache-control'], 'no-store')
            self.assertTrue(0 < r.json()['example_count'] <= 8)
        ids = [r.json()['id'] for r in results]
        self.assertNotEqual(*ids)
        pages = [self.client.get(f'/generation/runs/{i}/examples').json()['items'] for i in ids]
        self.assertEqual([x['candidate']['id'] for x in pages[0]], [x['candidate']['id'] for x in pages[1]])
        self.assertTrue(pages[0])
        for row in pages[0]:
            a = row['candidate']['arguments']
            self.assertEqual(set(a), {'a', 'b'})
            self.assertTrue(all(type(v) is int for v in a.values()))
            self.assertEqual(row['bindings'], [])
        self.assertEqual(self.counts(), (before[0]+2, before[1]+len(pages[0]), before[2]+2*len(pages[0])))

    def test_wrong_schema_and_association_rejected(self):
        before = self.counts()
        self.assertEqual(self.client.post(self.path(self.discovery_id, self.profile_id), json={}).status_code, 422)
        self.assertEqual(self.client.post(self.path(self.other_discovery_id, self.profile_id), json={}).status_code, 404)
        self.assertEqual(self.counts(), before)

    def test_payload_not_configurable(self):
        before = self.counts()
        for body in ({'probe_quota': 1}, {'schema': {}}, {'max_candidates': 999}):
            self.assertEqual(self.client.post(self.path(self.discovery_id, self.profile_id), json=body).status_code, 422)
        self.assertEqual(self.counts(), before)

    def test_busy_and_failed_persistence_no_new_rows(self):
        before = self.counts()
        self.assertTrue(api._demo_slot.acquire(False))
        try:
            self.assertEqual(self.client.post(self.path(self.discovery_id, self.profile_id), json={}).status_code, 503)
        finally:
            api._demo_slot.release()
        rid, pid, _ = self.fixture()
        with patch.object(api, 'persist_generation', side_effect=RuntimeError('private failure')):
            r = self.client.post(self.path(rid, pid), json={})
        self.assertEqual(r.status_code, 500)
        self.assertNotIn('private failure', r.text)
        self.assertEqual(self.counts(), before)
        self.assertFalse(api._demo_slot.locked())

    def test_external_origin_rejected(self):
        before = self.counts()
        response = self.client.post(self.path(self.discovery_id, self.profile_id), json={},
                                    headers={'Origin': 'https://external.example'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.counts(), before)

    def test_all_bundled_declarations_and_scoped_history(self):
        rid, _, _ = self.fixture()
        profiles = self.client.get(f'/discovery/runs/{rid}/tools').json()['items']
        self.assertTrue({'add','echo','read_note'} <= {p['name'] for p in profiles})
        for profile in profiles:
            pid = profile['id']
            path = f'/generation/seeds/{rid}/{pid}'
            self.assertTrue(self.client.get(path).json()['eligible'])
            created = self.client.post(path, json={})
            self.assertEqual(created.status_code, 201, created.text)
            self.assertGreater(created.json()['example_count'], 0)
            history = self.client.get(f'/discovery/runs/{rid}/generation-runs?profile_id={pid}').json()
            self.assertEqual([row['id'] for row in history['items']], [created.json()['id']])
        self.assertEqual(self.client.get('/discovery/runs?artifact_id=1').json()['total'], 0)

    def test_synthetic_structured_examples_and_diagnostics(self):
        from mcp.types import Tool
        from unittest.mock import AsyncMock
        from discovery.profiler import profile_tool
        from discovery.api import _fixture_digest
        from discovery.persistence import persist_discovery_run
        from models import DiscoveryRunTool
        from sqlalchemy import select
        from test_persistence import DiscoveryPersistenceTests as Fixtures
        schema = {'type':'object','required':['entry'], 'properties':{'entry':{
            'type':'object', 'required':['labels','ok'], 'properties':{
                'ok':{'type':'boolean'}, 'labels':{'type':'array','minItems':1,
                    'items':{'enum':['red','blue']}}}}}}
        for status, extra, accepted in [('complete',{},True),('partial',{},False),
                                        ('complete',{'patternProperties':{}},False)]:
            tool = Tool(name='synthetic_entry', inputSchema=dict(schema, **extra))
            with self.factory.begin() as db:
                run = persist_discovery_run(db, Fixtures.result(profile_tool(tool)), status=status,
                    limitations=["synthetic incomplete page"] if status=="partial" else [],
                    source='controlled_fixture', source_fingerprint=_fixture_digest(),
                    execution_environment={'id':'synthetic'})
                pid = db.scalar(select(DiscoveryRunTool.tool_profile_id).where(DiscoveryRunTool.run_id==run.id))
                path = f'/generation/seeds/{run.id}/{pid}'
            with patch('fixtures.sample_server.mcp.list_tools', new=AsyncMock(return_value=[tool])):
                availability = self.client.get(path).json()
                self.assertEqual(availability['eligible'], accepted, availability)
                response = self.client.post(path, json={})
                if not accepted:
                    self.assertTrue(availability['reason'])
                    self.assertEqual(response.status_code,422)
                    continue
                self.assertEqual(response.status_code,201,response.text)
                examples = self.client.get(f"/generation/runs/{response.json()['id']}/examples").json()['items']
                self.assertTrue(examples)
                for item in examples:
                    entry = item['candidate']['arguments']['entry']
                    self.assertIs(type(entry['ok']),bool)
                    self.assertTrue(entry['labels'] and set(entry['labels']) <= {'red','blue'})
