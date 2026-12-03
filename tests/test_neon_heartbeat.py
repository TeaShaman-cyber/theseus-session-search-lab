import datetime as dt
import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
from scripts.neon_heartbeat import TARGETS, allowed_window, api_read, budget_allows, heartbeat, main, query_one, parse_snapshot, SNAPSHOT_SQL

NOW = dt.datetime(2026, 12, 1, 8, tzinfo=dt.UTC)
TARGET = {'name': 'test', 'project': 'project', 'branch': 'branch', 'endpoint': 'endpoint'}


def project(used=0):
    return {'id': 'project', 'compute_time_seconds': used,
            'consumption_period_start': '2026-12-01T00:00:00Z',
            'consumption_period_end': '2027-01-01T00:00:00Z'}


def endpoint():
    return {'id': 'endpoint', 'branch_id': 'branch', 'project_id': 'project',
            'autoscaling_limit_min_cu': 0.25, 'autoscaling_limit_max_cu': 0.25,
            'disabled': False, 'type': 'read_write', 'host': 'ep-test.neon.tech', 'current_state': 'active'}


def snapshot():
    return dict(probe=1, postmaster_start='2026-12-01T07:00:00+00:00',
                db_stats_reset=None, statement_stats_reset='2026-12-01T07:00:00+00:00',
                blocks_read=10, blocks_hit=100, temp_bytes=0, deadlocks=0,
                sessions=1, statement_dealloc=0, search_calls=2, search_exec_ms=5.0,
                search_max_ms=3.0, browse_calls=1, browse_exec_ms=2.0,
                browse_max_ms=2.0)


class HeartbeatTests(unittest.TestCase):
    def test_window(self):
        self.assertTrue(allowed_window(NOW.replace(hour=7)))
        self.assertTrue(allowed_window(NOW.replace(hour=16, minute=59)))
        self.assertFalse(allowed_window(NOW.replace(hour=6, minute=59)))
        self.assertFalse(allowed_window(NOW.replace(hour=17)))

    def test_budget_limit(self):
        self.assertTrue(budget_allows(project(305999), NOW))
        self.assertFalse(budget_allows(project(306000), NOW))
        self.assertFalse(budget_allows(project(360000), NOW))

    def test_invalid_budget(self):
        for used in (None, -1, True, '0', float('nan'), float('inf')):
            with self.subTest(used=used):
                self.assertFalse(budget_allows(project(used), NOW))
        for start, end in [('2026-11-01T00:00:00Z', '2026-12-01T00:00:00Z'),
                           ('invalid', '2027-01-01T00:00:00Z'),
                           ('2026-12-01T00:00:00Z', None)]:
            p = project()
            p.update(consumption_period_start=start, consumption_period_end=end)
            self.assertFalse(budget_allows(p, NOW))

    def test_fail_closed(self):
        for p, e in [(project(306000), endpoint()), ({}, endpoint()),
                     (project(), dict(endpoint(), branch_id='wrong')),
                     (project(), dict(endpoint(), autoscaling_limit_max_cu=1)),
                     (project(), dict(endpoint(), disabled=True))]:
            calls = []
            def read(path, params=None, *, calls=calls, e=e, p=p):
                calls.append(path)
                return {'endpoint': e} if '/endpoints/' in path else {'project': p}
            def query(*args):
                self.fail('unexpected SQL')
            self.assertNotEqual(heartbeat(TARGET, NOW, read, query)['status'], 'ok')
            self.assertNotIn('/connection_uri', ' '.join(calls))

    def test_api_unavailable(self):
        def read(*args):
            raise TimeoutError('private detail')
        def query(*args):
            self.fail('unexpected SQL')
        self.assertEqual(heartbeat(TARGET, NOW, read, query)['status'], 'error')

    def test_success_and_scope(self):
        calls = []
        def read(path, params=None):
            calls.append((path, params))
            if path.endswith('/connection_uri'):
                self.assertEqual(params, {'branch_id': 'branch', 'endpoint_id': 'endpoint',
                                          'database_name': 'neondb', 'role_name': 'session_search_serving', 'pooled': 'false'})
                return {'uri': 'postgresql://session_search_serving:dummy@ep-test.neon.tech/neondb'}
            if '/endpoints/' in path:
                return {'endpoint': endpoint()}
            return {'project': project(100)}
        def query(uri, host):
            self.assertEqual(host, 'ep-test.neon.tech')
            return snapshot()
        result = heartbeat(TARGET, NOW, read, query)
        self.assertEqual(result['status'], 'ok')
        self.assertNotIn('dummy', str(result))
        self.assertEqual(result['probe_version'], 2)
        self.assertEqual(result['pre_state'], 'active')
        self.assertEqual(result['db_stats']['search_calls'], 2)
        self.assertGreaterEqual(result['elapsed_ms'], 0)

    def test_timeout_keeps_elapsed_and_pre_state(self):
        def read(path, params=None):
            if path.endswith('/connection_uri'):
                return {'uri': 'dummy'}
            if '/endpoints/' in path:
                return {'endpoint': dict(endpoint(), current_state='idle')}
            return {'project': project()}
        def query(*args):
            raise TimeoutError('secret')
        result = heartbeat(TARGET, NOW, read, query)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['pre_state'], 'idle')
        self.assertGreaterEqual(result['elapsed_ms'], 0)
        self.assertNotIn('secret', str(result))

    def test_snapshot_schema_is_fail_closed(self):
        self.assertEqual(parse_snapshot(json.dumps(snapshot())), snapshot())
        for data in [dict(snapshot(), query='private'), dict(snapshot(), search_calls=-1),
                     dict(snapshot(), search_exec_ms=float('inf')),
                     dict(snapshot(), blocks_read=True), dict(snapshot(), statement_dealloc=-1), dict(snapshot(), postmaster_start='secret')]:
            self.assertFalse(parse_snapshot(json.dumps(data)))
        self.assertFalse(parse_snapshot('private'))



class RuntimeBoundaryTests(unittest.TestCase):
    def test_six_current_data_targets(self):
        expected = (
            ('chatgpt-0001', 'royal-dawn-70427749', 'br-spring-star-bdw8umjh', 'ep-blue-pine-bdkanukb'),
            ('chatgpt-0002', 'noisy-scene-85371900', 'br-lingering-wave-beru919m', 'ep-dawn-voice-be0eym34'),
            ('chatgpt-0003', 'dawn-union-96216334', 'br-damp-brook-bd0c23cr', 'ep-lively-term-bd7cyyvg'),
            ('deepseek-0001', 'morning-tooth-71193579', 'br-withered-snow-b5amv40x', 'ep-tiny-wave-b5w6yp3q'),
            ('gemini-0001', 'shiny-hall-63095645', 'br-weathered-star-bdffvjac', 'ep-noisy-thunder-bdjxsjla'),
            ('xai-0001', 'wild-surf-61625738', 'br-floral-morning-b5kactgx', 'ep-old-voice-b5qlj8vt'),
        )
        self.assertEqual(TARGETS, expected)

    def test_service_timeout_covers_all_sequential_attempts(self):
        unit = (Path(__file__).resolve().parents[1] / 'ops/exe-dev/session-search-heartbeat.service').read_text()
        seconds = int(next(line.split('=', 1)[1] for line in unit.splitlines()
                           if line.startswith('TimeoutStartSec=')))
        self.assertGreater(seconds, len(TARGETS) * (3 * 8 + 10))


    def test_api_proxy_request(self):
        with patch('scripts.neon_heartbeat.urllib.request.urlopen') as open_url:
            open_url.return_value.__enter__.return_value = io.BytesIO(b'{"project":{"id":"test"}}')
            self.assertEqual(api_read('/projects/test', {'pooled': 'false'}), {'project': {'id': 'test'}})
            open_url.assert_called_once_with(
                'https://neon.int.exe.xyz/api/v2/projects/test?pooled=false', timeout=8)

    def test_wrong_uri_never_connects(self):
        for uri in (
            'https://example.net/neondb',
            'postgresql://session_search_serving:dummy@other.neon.tech/neondb',
            'postgresql://owner:dummy@ep-test.neon.tech/neondb',
            'postgresql://session_search_serving@ep-test.neon.tech/neondb',
            'postgresql://session_search_serving:dummy@ep-test.neon.tech/other',
        ):
            with self.subTest(uri=uri), patch('scripts.neon_heartbeat.subprocess.run') as run:
                self.assertFalse(query_one(uri, 'ep-test.neon.tech'))
                run.assert_not_called()

    def test_sql_boundary(self):
        uri = 'postgresql://session_search_serving:dummy@ep-test.neon.tech/neondb'
        with patch('scripts.neon_heartbeat.subprocess.run') as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(snapshot())+'\n')
            self.assertTrue(query_one(uri, 'ep-test.neon.tech'))
            args, kwargs = run.call_args
            self.assertEqual(args[0][-2:], ['-c', SNAPSHOT_SQL])
            self.assertNotIn('dummy', str(args))
            self.assertEqual(kwargs['env']['PGSSLMODE'], 'verify-full')
            self.assertIn('default_transaction_read_only=on', kwargs['env']['PGOPTIONS'])
            self.assertEqual(kwargs['env']['PGUSER'], 'session_search_serving')
            run.return_value = SimpleNamespace(returncode=1, stdout='')
            self.assertFalse(query_one(uri, 'ep-test.neon.tech'))

    def test_outside_window(self):
        with patch('sys.argv', ['heartbeat']), patch('scripts.neon_heartbeat.allowed_window', return_value=False), \
                patch('scripts.neon_heartbeat.heartbeat') as probe, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(), 0)
            probe.assert_not_called()
            self.assertEqual(json.loads(output.getvalue())['status'], 'outside_window')

    def test_smoke_is_bounded_and_reports_failure(self):
        with patch('sys.argv', ['heartbeat', '--smoke']), \
                patch('scripts.neon_heartbeat.heartbeat', side_effect=[
                    {'status': 'ok'}, {'status': 'ok'}, {'status': 'error'},
                    {'status': 'ok'}, {'status': 'ok'}, {'status': 'ok'}]) as probe, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(), 1)
            self.assertEqual(probe.call_count, 6)
            self.assertEqual(len(output.getvalue().splitlines()), 6)

    def test_window_closes_mid_run(self):
        with patch('sys.argv', ['heartbeat']), \
                patch('scripts.neon_heartbeat.allowed_window', side_effect=[True, True, False]), \
                patch('scripts.neon_heartbeat.heartbeat', return_value={'status': 'ok'}) as probe, redirect_stdout(io.StringIO()):
            self.assertEqual(main(), 0)
            self.assertEqual(probe.call_count, 1)


if __name__ == '__main__':
    unittest.main()
