#!/usr/bin/env python3
"""Budget-limited read-only heartbeat for the six accepted Session Search data endpoints."""
import argparse
import datetime as dt
from decimal import Decimal
import json
import math
import os
import subprocess
import time
import urllib.parse
import urllib.request

API = 'https://neon.int.exe.xyz/api/v2'
LIMIT_SECONDS = 85 * 3600
FIXED_CU = Decimal('0.25')
ROLE = 'session_search_serving'
TARGETS = (
    ('chatgpt-0001', 'royal-dawn-70427749', 'br-spring-star-bdw8umjh', 'ep-blue-pine-bdkanukb'),
    ('chatgpt-0002', 'noisy-scene-85371900', 'br-lingering-wave-beru919m', 'ep-dawn-voice-be0eym34'),
    ('chatgpt-0003', 'dawn-union-96216334', 'br-damp-brook-bd0c23cr', 'ep-lively-term-bd7cyyvg'),
    ('deepseek-0001', 'morning-tooth-71193579', 'br-withered-snow-b5amv40x', 'ep-tiny-wave-b5w6yp3q'),
    ('gemini-0001', 'shiny-hall-63095645', 'br-weathered-star-bdffvjac', 'ep-noisy-thunder-bdjxsjla'),
    ('xai-0001', 'wild-surf-61625738', 'br-floral-morning-b5kactgx', 'ep-old-voice-b5qlj8vt'),
)


# Fixed read-only query; aggregate only our serving role and known query families.
# No query text or parameters are returned to the caller.
SNAPSHOT_SQL = """
WITH serving AS (
 SELECT calls, total_exec_time, max_exec_time,
        CASE WHEN query LIKE 'SELECT session_search.search_generation_grouped_v3(%'
             THEN 'search'
             WHEN query LIKE 'SELECT session_search.read_generation_session_v1(%'
             THEN 'browse' END AS family
 FROM pg_stat_statements
 WHERE dbid = (SELECT oid FROM pg_database WHERE datname=current_database())
 AND userid = (SELECT oid FROM pg_roles WHERE rolname=current_user)
), totals AS (
 SELECT coalesce(sum(calls) FILTER (WHERE family='search'),0) AS search_calls,
        coalesce(sum(total_exec_time) FILTER (WHERE family='search'),0) AS search_exec_ms,
        coalesce(max(max_exec_time) FILTER (WHERE family='search'),0) AS search_max_ms,
        coalesce(sum(calls) FILTER (WHERE family='browse'),0) AS browse_calls,
        coalesce(sum(total_exec_time) FILTER (WHERE family='browse'),0) AS browse_exec_ms,
        coalesce(max(max_exec_time) FILTER (WHERE family='browse'),0) AS browse_max_ms
 FROM serving
)
SELECT json_build_object(
 'probe',1,'postmaster_start',pg_postmaster_start_time(),
 'db_stats_reset',d.stats_reset,
 'statement_stats_reset',(SELECT stats_reset FROM pg_stat_statements_info),
 'statement_dealloc',(SELECT dealloc FROM pg_stat_statements_info),
 'blocks_read',d.blks_read,'blocks_hit',d.blks_hit,'temp_bytes',d.temp_bytes,
 'deadlocks',d.deadlocks,'sessions',d.sessions,
 'search_calls',t.search_calls,'search_exec_ms',t.search_exec_ms,'search_max_ms',t.search_max_ms,
 'browse_calls',t.browse_calls,'browse_exec_ms',t.browse_exec_ms,'browse_max_ms',t.browse_max_ms)
FROM pg_stat_database d CROSS JOIN totals t WHERE d.datname=current_database()
"""
COUNT_FIELDS = ('blocks_read', 'blocks_hit', 'temp_bytes', 'deadlocks', 'sessions',
                'search_calls', 'browse_calls', 'statement_dealloc')
TIME_FIELDS = ('search_exec_ms', 'search_max_ms', 'browse_exec_ms', 'browse_max_ms')
EPOCH_FIELDS = ('postmaster_start', 'db_stats_reset', 'statement_stats_reset')


def parse_snapshot(raw):
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {
                'probe', *COUNT_FIELDS, *TIME_FIELDS, *EPOCH_FIELDS}:
            return False
        if type(data['probe']) is not int or data['probe'] != 1:
            return False
        if any(type(data[k]) is not int or data[k] < 0 for k in COUNT_FIELDS):
            return False
        if any(type(data[k]) not in (int, float) or not math.isfinite(data[k])
               or data[k] < 0 for k in TIME_FIELDS):
            return False
        for key in EPOCH_FIELDS:
            if key == 'db_stats_reset' and data[key] is None:
                continue
            stamp = dt.datetime.fromisoformat(data[key])
            if stamp.tzinfo is None:
                return False
            data[key] = stamp.isoformat()
        return data
    except (ValueError, TypeError, OverflowError):
        return False


def allowed_window(now):
    return 7 <= now.astimezone(dt.timezone.utc).hour < 17


def budget_allows(project, now):
    used = project.get('compute_time_seconds')
    if type(used) not in (int, float) or not math.isfinite(used) or not 0 <= used < LIMIT_SECONDS:
        return False
    try:
        start = dt.datetime.fromisoformat(project['consumption_period_start'])
        end = dt.datetime.fromisoformat(project['consumption_period_end'])
        month = now.astimezone(dt.timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_month = (month.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        return start == month and end == next_month and start <= now < end
    except (KeyError, TypeError, ValueError):
        return False


def api_read(path, params=None):
    url = API + path
    if params:
        url += '?' + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=8) as response:
        return json.load(response)


def query_one(uri, host):
    parsed = urllib.parse.urlsplit(uri)
    if (parsed.scheme not in ('postgresql', 'postgres') or parsed.hostname != host
            or not host.endswith('.neon.tech') or parsed.username != ROLE
            or parsed.path != '/neondb' or not parsed.password):
        return False
    env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
    env.update(PGHOST=host, PGPORT=str(parsed.port or 5432), PGDATABASE='neondb',
               PGUSER=ROLE, PGPASSWORD=urllib.parse.unquote(parsed.password),
               PGSSLMODE='verify-full', PGSSLROOTCERT='/etc/ssl/certs/ca-certificates.crt',
               PGCONNECT_TIMEOUT='5', PGAPPNAME='theseus-session-search-heartbeat',
               PGOPTIONS='-c statement_timeout=3000 -c default_transaction_read_only=on')
    proc = subprocess.run(['/bin/psql', '-XAtw', '-v', 'ON_ERROR_STOP=1', '-c', SNAPSHOT_SQL],
                          env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    return parse_snapshot(proc.stdout) if proc.returncode == 0 else False


def heartbeat(target, now, read=api_read, query=query_one):
    result = {'shard': target['name'], 'status': 'error', 'probe_version': 2}
    start = None
    path = '/projects/' + target['project']
    try:
        project = read(path)['project']
        if project.get('id') != target['project'] or not budget_allows(project, now):
            return dict(result, status='budget_or_usage_unavailable')
        result['cu_hours'] = round(project['compute_time_seconds'] / 3600, 3)
        endpoint = read(path + '/endpoints/' + target['endpoint'])['endpoint']
        if (endpoint.get('id') != target['endpoint'] or endpoint.get('branch_id') != target['branch']
                or endpoint.get('project_id') != target['project'] or endpoint.get('disabled') is not False
                or endpoint.get('type') != 'read_write'
                or Decimal(str(endpoint.get('autoscaling_limit_min_cu'))) != FIXED_CU
                or Decimal(str(endpoint.get('autoscaling_limit_max_cu'))) != FIXED_CU):
            return dict(result, status='target_mismatch')
        state = endpoint.get('current_state')
        result['pre_state'] = state if state in ('active', 'idle', 'init') else 'unknown'
        uri = read(path + '/connection_uri', {
            'branch_id': target['branch'], 'endpoint_id': target['endpoint'],
            'database_name': 'neondb', 'role_name': ROLE, 'pooled': 'false',
        })['uri']
        start = time.monotonic()
        stats = query(uri, endpoint['host'])
        result['elapsed_ms'] = round((time.monotonic() - start) * 1000, 1)
        if not stats:
            return dict(result, status='query_failed')
        return dict(result, status='ok', db_stats=stats)
    except Exception as exc:
        # Never output provider response bodies, connection data, or SQL errors.
        if start is not None:
            result['elapsed_ms'] = round((time.monotonic() - start) * 1000, 1)
        return dict(result, error_type=type(exc).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--smoke', action='store_true', help='one budget-guarded pass outside the daily window')
    args = parser.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    if not args.smoke and not allowed_window(now):
        print(json.dumps({'status': 'outside_window'}))
        return 0
    failed = False
    for name, project, branch, endpoint in TARGETS:
        now = dt.datetime.now(dt.timezone.utc)
        if not args.smoke and not allowed_window(now):
            break
        result = heartbeat(dict(name=name, project=project, branch=branch, endpoint=endpoint), now)
        print(json.dumps(result), flush=True)
        failed |= result['status'] != 'ok'
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
