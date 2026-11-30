import datetime as dt
import unittest
from scripts.neon_heartbeat import allowed_window, budget_allows, heartbeat

NOW = dt.datetime(2026, 12, 1, 8, tzinfo=dt.timezone.utc)
TARGET = {'name': 'test', 'project': 'project', 'branch': 'branch', 'endpoint': 'endpoint'}


def project(used=0):
    return {'id': 'project', 'compute_time_seconds': used,
            'consumption_period_start': '2026-12-01T00:00:00Z',
            'consumption_period_end': '2027-01-01T00:00:00Z'}


def endpoint():
    return {'id': 'endpoint', 'branch_id': 'branch', 'project_id': 'project',
            'autoscaling_limit_min_cu': 0.25, 'autoscaling_limit_max_cu': 0.25,
            'disabled': False, 'type': 'read_write', 'host': 'ep-test.neon.tech'}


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
            def read(path, params=None):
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
            return True
        result = heartbeat(TARGET, NOW, read, query)
        self.assertEqual(result['status'], 'ok')
        self.assertNotIn('dummy', str(result))


if __name__ == '__main__':
    unittest.main()
