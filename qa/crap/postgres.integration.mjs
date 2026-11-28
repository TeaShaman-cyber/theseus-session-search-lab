import assert from 'node:assert/strict';
import { lstatSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import pg from 'pg';
import { makeRouterHandler } from '../../functions/router/handler.mjs';
import { makeShardHandler } from '../../functions/shard/handler.mjs';

const generation = 'a'.repeat(64);
const routerToken = 'qa-router-only';
const shardToken = 'qa-shard-only';

test('real PostgreSQL reader: router, shard, pinning, grouping and pagination', async (t) => {
  const socket = process.env.SESSION_CRAP_PG_SOCKET;
  assert.match(socket ?? '', /^\/tmp\/sspg\.[A-Za-z0-9]+\/socket$/);
  assert.ok(lstatSync(join(socket, '.s.PGSQL.5432')).isSocket());
  const client = new pg.Client({
    host: socket, port: 5432, user: 'postgres', database: 'postgres',
    password: '', ssl: false, connectionTimeoutMillis: 5000,
  });
  await client.connect();
  t.after(() => client.end());
  await client.query('SET ROLE session_search_reader');
  await assert.rejects(client.query('SELECT count(*) FROM session_search.messages'), { code: '42501' });

  const shard = makeShardHandler(async (call) => {
    const result = await client.query(call.text, call.values);
    return result.rows[0].result;
  }, { authToken: shardToken });
  const router = makeRouterHandler({
    catalog: [{
      shard_id: 'synthetic-shard', provider: 'synthetic',
      state: 'READY', generation_id: generation, url: 'https://shard.test/search',
    }],
    fetchImpl: (url, init) => shard.fetch(new Request(url, init)),
    authToken: routerToken, shardAuthToken: shardToken,
  });
  const ask = async (query, search_mode) => {
    const response = await router.fetch(new Request('https://router.test/search', {
      method: 'POST',
      headers: { authorization: 'Bearer ' + routerToken, 'content-type': 'application/json' },
      body: JSON.stringify({ query, search_mode, scopes: ['dialogue'] }),
    }));
    assert.equal(response.status, 200);
    return response.json();
  };
  const strict = await ask('copper compass', 'strict');
  assert.equal(strict.status, 'FOUND');
  assert.equal(strict.groups.length, 1);
  assert.equal(strict.groups[0].occurrence_count, 2);
  assert.equal(strict.groups[0].representative.generation_id, generation);
  assert.deepEqual(strict.unavailable_shards, []);
  assert.equal((await ask('copper impossible', 'strict')).status, 'NO_SIGNAL');
  assert.equal((await ask('copper impossible', 'recall')).status, 'FOUND');

  const browse = async (body) => {
    const response = await shard.fetch(new Request('https://shard.test/session-read', {
      method: 'POST',
      headers: { authorization: 'Bearer ' + shardToken, 'content-type': 'application/json' },
      body: JSON.stringify(body),
    }));
    return { status: response.status, result: await response.json() };
  };
  const first = await browse({ generation_id: generation, session_id: 'synthetic-session', limit: 1, max_chars: 6 });
  assert.equal(first.status, 200);
  assert.equal(first.result.messages[0].text, 'copper');
  assert.equal(first.result.has_more, true);
  assert.equal(first.result.generation_binding, 'router_pinned_v1');
  const position = first.result.next_position;
  const second = await browse({ generation_id: generation, session_id: 'synthetic-session', ...position, limit: 1, max_chars: 20 });
  assert.equal(second.status, 200);
  assert.equal(second.result.messages[0].text, ' compass');
  const missing = await browse({ generation_id: 'c'.repeat(64), session_id: 'synthetic-session' });
  assert.equal(missing.status, 503);
  assert.equal(missing.result.error, 'QUERY_FAILED');
});
