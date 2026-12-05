import json
import tempfile
import unittest
from pathlib import Path

from looptill.studio import CHUNK, RunStore, handler_for


class StudioTests(unittest.TestCase):
    def test_terminal_route_requires_checkpoint_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / 'demo'
            run.mkdir()
            state = {
                'status': 'suspended', 'iteration': 1, 'step': 'fix',
                'reason': 'configured transition after fix: blocked',
                'config': {'steps': [{'id': 'fix', 'type': 'command',
                                      'on': {'blocked': 'suspend', 'failure': 'failed'}}],
                           'finish': {'type': 'condition'}},
                'history': [{'sequence': 4, 'iteration': 1, 'step': 'fix', 'outcome': 'blocked'}],
            }
            store = RunStore(root)

            def terminal(**overrides):
                (run / 'state.json').write_text(json.dumps({**state, **overrides}))
                return store.detail('demo')['terminalEdge']

            self.assertEqual(terminal(), {'from': 'fix', 'outcome': 'blocked', 'to': 'suspend'})
            self.assertIsNone(terminal(reason='approval required'))
            self.assertIsNone(terminal(reason='agent budget reached or telemetry missing; inspect completed result',
                                       pending_result={'step': 'fix', 'sequence': 4}))
            self.assertIsNone(terminal(pending_result={'step': 'fix', 'sequence': 4}))
            self.assertIsNone(terminal(reason=None))
            self.assertIsNone(terminal(history=[]))
            self.assertIsNone(terminal(iteration=2))
            self.assertIsNone(terminal(step='approval'))
            self.assertIsNone(terminal(status='failed'))
            self.assertEqual(terminal(status='failed', reason='configured transition after fix: failure',
                                      history=[{'sequence': 4, 'iteration': 1, 'step': 'fix', 'outcome': 'failure'}]),
                             {'from': 'fix', 'outcome': 'failure', 'to': 'failed'})
            self.assertEqual(terminal(status='completed', step='finish', reason='finish condition satisfied',
                                      history=[{'sequence': 5, 'iteration': 1, 'step': 'finish', 'outcome': 'true'}]),
                             {'from': 'finish', 'outcome': 'true', 'to': 'end'})

    def test_run_evidence_and_bounded_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / 'demo'
            run.mkdir()
            state = {
                'name': 'Demo', 'status': 'suspended', 'iteration': 1,
                'config': {'steps': [{'id': 'review', 'type': 'agent', 'agent': 'reviewer'}],
                           'agents': {'reviewer': {'provider': 'omp', 'prompt': 'private'}},
                           'finish': {'type': 'condition'}, 'limits': {'max_iterations': 5}},
                'history': [{'sequence': 1, 'iteration': 1, 'step': 'review', 'outcome': 'success'}],
            }
            (run / 'state.json').write_text(json.dumps(state))
            (run / 'events.jsonl').write_bytes(b'{"type":"step_started"}\n{"partial":')
            artifact = run / 'artifacts' / '000001-review'
            artifact.mkdir(parents=True)
            (artifact / 'stdout.log').write_text('hello')
            (artifact / 'stderr.log').symlink_to(run / 'state.json')
            store = RunStore(root)
            self.assertEqual(store.runs()[0]['id'], 'demo')
            detail = store.detail('demo')
            self.assertEqual(detail['graph']['nodes'][0]['provider'], 'omp')
            self.assertIn({'from': 'finish', 'to': 'review', 'outcome': 'next iteration'},
                          detail['graph']['edges'])
            self.assertNotIn('private', json.dumps(detail))
            events = store.events('demo', 0)
            self.assertEqual(events['items'], [{'type': 'step_started'}])
            self.assertEqual(store.events('demo', events['offset'])['items'], [])
            (run / 'events.jsonl').write_bytes(b'x' * (CHUNK + 4) + b'\n{"type":"run_status"}\n')
            oversized = store.events('demo', 0)
            self.assertEqual(oversized['offset'], CHUNK)
            self.assertEqual(store.events('demo', CHUNK)['items'], [{'type': 'run_status'}])
            self.assertEqual(store.log('demo', '1', 'stdout', 0)['text'], 'hello')
            (artifact / 'stdout.log').write_bytes(b'a' * CHUNK + b'last')
            latest = store.log('demo', '1', 'stdout', None)
            self.assertEqual(latest['start'], 4)
            self.assertEqual(len(latest['text']), CHUNK)
            self.assertTrue(latest['text'].endswith('last'))
            with self.assertRaises(OSError):
                store.log('demo', '1', 'stderr', 0)
            with self.assertRaises(ValueError):
                store.detail('..')

    def test_legacy_and_unreadable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'legacy').mkdir()
            (root / 'legacy' / 'state.json').write_text('{"history":[]}')
            (root / 'broken').mkdir()
            (root / 'broken' / 'state.json').write_text('{')
            store = RunStore(root)
            self.assertIsNone(store.detail('legacy')['graph'])
            self.assertEqual(store.runs()[0]['status'], 'unknown')
            self.assertEqual(store.runs()[1]['status'], 'unreadable')

    def test_project_run_root_cannot_traverse_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'project'
            project.mkdir()
            (root / 'runs').mkdir()
            (project / '.looptill').symlink_to(root, target_is_directory=True)
            store = RunStore(project / '.looptill' / 'runs', project=project)
            with self.assertRaises(OSError):
                store.runs()

    def test_http_session_and_origin_checks(self):
        from io import BytesIO
        from types import SimpleNamespace
        from unittest.mock import Mock

        store = Mock()
        store.runs.return_value = []
        handler = object.__new__(handler_for(store, 'test-key'))
        handler.server = SimpleNamespace(server_port=8765)
        handler.path = '/api/runs'
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = BytesIO()
        handler.headers = {'Host': '127.0.0.1:8765'}
        handler.do_GET()
        handler.send_response.assert_called_with(403)
        store.runs.assert_not_called()

        handler.headers['Authorization'] = 'Bearer test-key'
        handler.headers['Origin'] = 'http://elsewhere.test'
        handler.do_GET()
        handler.send_response.assert_called_with(403)
        store.runs.assert_not_called()

        del handler.headers['Origin']
        handler.do_GET()
        handler.send_response.assert_called_with(200)
        store.runs.assert_called_once_with()
