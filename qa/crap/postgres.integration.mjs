import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { lstatSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import pg from 'pg';
import { makeRouterHandler } from '../../functions/router/handler.mjs';
import { makeShardHandler } from '../../functions/shard/handler.mjs';
import { makeSessionBrowser } from '../../functions/router/session-browse.mjs';
import { makeSemanticEvidenceReader } from '../../functions/router/semantic-evidence.mjs';
import { createNoopTelemetry } from '../../functions/telemetry.mjs';
import { makeSemanticJournal } from '../../functions/router/semantic-journal.mjs';
import { makeFeedbackWriter, makeFeedbackReader } from '../../functions/router/feedback.mjs';

const generation = 'a'.repeat(64);
const routerToken = 'qa-router-only';
const shardToken = 'qa-shard-only';

async function connectFixture(t) {
  const socket = process.env.SESSION_CRAP_PG_SOCKET;
  assert.match(socket ?? '', /^\/tmp\/sspg\.[A-Za-z0-9]+\/socket$/);
  assert.ok(lstatSync(join(socket, '.s.PGSQL.5432')).isSocket());
  const client = new pg.Client({
    host: socket, port: 5432, user: 'postgres', database: 'postgres',
    password: '', ssl: false, connectionTimeoutMillis: 5000,
  });
  await client.connect();
  t.after(() => client.end());
  return client;
}

test('real PostgreSQL reader: router, shard, pinning, grouping and pagination', async (t) => {
  const client = await connectFixture(t);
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
  const evidenceBrowser = makeSessionBrowser({
    catalog: [{ shard_id: 'synthetic-shard', provider: 'synthetic', state: 'READY', generation_id: generation, url: 'https://shard.test/search' }],
    fetchImpl: (url, init) => shard.fetch(new Request(url, init)), shardAuthToken: shardToken,
    shardTimeoutMs: 5000, telemetry: createNoopTelemetry(),
  });
  const readEvidence = makeSemanticEvidenceReader(evidenceBrowser, { pageChars: 6 });
  const locator = { shard_id: 'synthetic-shard', generation_id: generation, session_id: 'synthetic-session',
    message_id: first.result.messages[0].message_id, ordinal: first.result.messages[0].ordinal,
    text_sha: createHash('sha256').update('copper compass').digest('hex') };
  const evidence = await readEvidence(locator);
  assert.equal(evidence.text, 'copper compass');
  assert.equal(evidence.occurrence.generation_id, generation);
  assert.equal(evidence.occurrence.message_id, locator.message_id);
  await assert.rejects(readEvidence({ ...locator, text_sha: 'b'.repeat(64) }), /SEMANTIC_SOURCE_DIGEST/);
  await assert.rejects(readEvidence(locator), /SEMANTIC_SOURCE_CLOSED/);
  await assert.rejects(makeSemanticEvidenceReader(evidenceBrowser)({ ...locator, generation_id: 'c'.repeat(64) }), /SEMANTIC_SOURCE_UNAVAILABLE/);
  const missing = await browse({ generation_id: 'c'.repeat(64), session_id: 'synthetic-session' });
  assert.equal(missing.status, 503);
  assert.equal(missing.result.error, 'QUERY_FAILED');
});


test('real PostgreSQL pilot journal and existing feedback preserve the completion denominator', async (t) => {
  const client = await connectFixture(t);
  const query = async (text, values) => (await client.query(text, values)).rows;
  const journal = makeSemanticJournal(query);
  const writer = makeFeedbackWriter(query);
  const reader = makeFeedbackReader(query);
  const refs = ['1', '2', '3', '4'].map(x => x.repeat(32));
  for (const ref of refs) await journal.admit(ref);
  await journal.finish(refs[0], 'FOUND');
  await journal.finish(refs[0], 'FOUND');
  await journal.finish(refs[1], 'NO_SIGNAL');
  await journal.finish(refs[2], 'FAILED');
  await assert.rejects(journal.finish(refs[0], 'FAILED'), /SEMANTIC_JOURNAL_CONFLICT/);
  await assert.rejects(journal.admit(refs[3]), /SEMANTIC_JOURNAL_CONFLICT/);
  const args = { baseline_request_ref: refs[0], failure_class: 'none',
    operator: { name: 'semantic_pilot_assessment', version: 'v1' }, outcome: 'unknown', notes: 'usefulness: useful' };
  const ack = await writer(args);
  assert.equal(ack.status, 'RECORDED');
  assert.equal((await writer(args)).status, 'UNCHANGED');
  assert.equal((await reader({feedback_ref: ack.feedback_ref})).feedback.baseline_request_ref, refs[0]);
  const observed = await query('SELECT request_ref,status,terminal_at IS NOT NULL AS terminal FROM session_feedback.semantic_requests_v1 WHERE request_ref=ANY($1::text[]) ORDER BY request_ref', [refs]);
  assert.deepEqual(observed.map(row => [row.status,row.terminal]), [['FOUND',true],['NO_SIGNAL',true],['FAILED',true],['ADMITTED',false]]);
  const eligible = observed.filter(row => ['FOUND','NO_SIGNAL','TRUNCATED'].includes(row.status)).map(row => row.request_ref);
  const assessed = await query(`SELECT DISTINCT record->'feedback'->>'baseline_request_ref' AS request_ref FROM session_feedback.records_v0 WHERE record->'feedback'->'operator'->>'name'='semantic_pilot_assessment' AND record->'feedback'->>'baseline_request_ref'=ANY($1::text[])`, [eligible]);
  assert.equal(eligible.length,2);
  assert.deepEqual(assessed,[{request_ref:refs[0]}]);
  await assert.rejects(client.query('UPDATE session_feedback.semantic_requests_v1 SET terminal_at=NULL WHERE request_ref=$1', [refs[0]]), { code: '23514' });
});
