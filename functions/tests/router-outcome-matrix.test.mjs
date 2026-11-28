import test from 'node:test';
import assert from 'node:assert/strict';
import { mergeShardOutcomes, mergeGroupedShardOutcomes, applySourceSnapshotOverlay } from '../router/core.mjs';

const a = { shard_id: 'chatgpt-0001', provider: 'chatgpt', generation_id: 'a'.repeat(64), state: 'READY' };
const b = { shard_id: 'gemini-0001', provider: 'gemini', generation_id: 'b'.repeat(64), state: 'READY' };
const hit = { session_id: 's', message_id: 'm', ordinal: 1, text: 'healthy', provider: 'wrong', shard_id: 'wrong', generation_id: 'wrong' };
const group = { text: 'healthy', representative: hit, occurrences: [hit], occurrence_count: 1 };

function success(shard, grouped, empty = false) {
  return { shard, ok: true, body: { generation_id: shard.generation_id,
    ...(grouped ? { grouping: 'exact_text_v1', groups: empty ? [] : [group], candidate_count: empty ? 0 : 1 }
      : { hits: empty ? [] : [hit] }) } };
}

for (const [name, merge, grouped, field] of [
  ['flat', mergeShardOutcomes, false, 'hits'],
  ['grouped', mergeGroupedShardOutcomes, true, 'groups'],
]) {
  test(name + ' outcome failure matrix preserves healthy results and provenance', () => {
    const stale = success(b, grouped);
    stale.body.generation_id = a.generation_id;
    const cases = [
      [{ ...b, state: 'BUILDING' }, success(b, grouped), 'NOT_READY', false],
      [b, null, 'QUERY_FAILED', true],
      [b, { shard: b, ok: false }, 'QUERY_FAILED', true],
      [b, { shard: b, ok: false, reason: 'TIMEOUT' }, 'TIMEOUT', true],
      [b, { shard: b, ok: true }, 'STALE_GENERATION', true],
      [b, stale, 'STALE_GENERATION', true],
    ];
    for (const [selected, outcome, reason, queried] of cases) {
      for (const healthy of [false, true]) {
        const outcomes = [success(a, grouped, !healthy), ...(outcome ? [outcome] : [])];
        const result = merge([selected, a], outcomes, 8);
        assert.equal(result.status, 'PARTIAL', reason);
        assert.deepEqual(result.unavailable_shards, [{ shard_id: b.shard_id, reason }]);
        assert.deepEqual(result.queried_shards, queried ? [b.shard_id, a.shard_id] : [a.shard_id]);
        assert.equal(result[field].length, Number(healthy));
        if (healthy) {
          const item = grouped ? result.groups[0].representative : result.hits[0];
          assert.deepEqual([item.provider, item.shard_id, item.generation_id], [a.provider, a.shard_id, a.generation_id]);
        }
      }
    }
  });
  test(name + ' distinguishes empty complete coverage from unavailable coverage', () => {
    const complete = merge([a,b], [success(a, grouped, true), success(b, grouped, true)], 8);
    assert.equal(complete.status, 'NO_SIGNAL');
    assert.deepEqual(complete[field], []);
    assert.deepEqual(complete.unavailable_shards, []);
    const missing = merge([b,a], [], 8);
    assert.equal(missing.status, 'PARTIAL');
    assert.deepEqual(missing.unavailable_shards, [
      { shard_id: a.shard_id, reason: 'QUERY_FAILED' },
      { shard_id: b.shard_id, reason: 'QUERY_FAILED' },
    ]);
  });
}

test('grouped rejects unconfirmed or invalid payloads atomically', () => {
  const cases = [
    [{ grouping: 'unknown', groups: [group] }, 'GROUPING_NOT_CONFIRMED'],
    [{ grouping: 'exact_text_v1', groups: {} }, 'GROUPING_NOT_CONFIRMED'],
    ...[null, [], { ...group, text: 1 }, { ...group, representative: [] },
      { ...group, occurrences: null }, { ...group, occurrence_count: 2 }]
      .map(invalid => [{ grouping: 'exact_text_v1', groups: [group, invalid] }, 'GROUP_PAYLOAD_INVALID']),
  ];
  for (const [body, reason] of cases) {
    const result = mergeGroupedShardOutcomes([a,b], [success(a, true),
      { shard: b, ok: true, body: { generation_id: b.generation_id, ...body } }], 8);
    assert.equal(result.status, 'PARTIAL');
    assert.deepEqual(result.unavailable_shards, [{ shard_id: b.shard_id, reason }]);
    assert.equal(result.candidate_group_count, 1);
    assert.equal(result.groups[0].occurrence_count, 1);
    assert.equal(result.groups[0].occurrences[0].shard_id, a.shard_id);
  }
});

test('snapshot overlay rejects malformed envelope and out-of-scope providers', () => {
  const snapshot = { source_scope: 'GEMINI_APPS_ACTIVITY', observed_through: 450,
    basis: 'provider_takeout_request_receipt', accepted_set_sha256: 'e'.repeat(64) };
  const catalog = [a,b];
  for (const raw of [null, undefined, '']) assert.equal(applySourceSnapshotOverlay(catalog, raw), catalog);
  for (const raw of ['{', 'null', '1', '[]', '{}', JSON.stringify({ chatgpt: snapshot })]) {
    assert.throws(() => applySourceSnapshotOverlay(catalog, raw), /SESSION_SEARCH_SOURCE_SNAPSHOTS_INVALID/);
  }
  assert.throws(() => applySourceSnapshotOverlay([a], JSON.stringify({ gemini: snapshot })), /SESSION_SEARCH_SOURCE_SNAPSHOTS_INVALID/);
  const result = applySourceSnapshotOverlay(catalog, JSON.stringify({ gemini: snapshot }));
  assert.equal(result[0], a);
  assert.deepEqual(result[1].source_snapshot, snapshot);
  assert.equal(Object.hasOwn(b, 'source_snapshot'), false);
});
