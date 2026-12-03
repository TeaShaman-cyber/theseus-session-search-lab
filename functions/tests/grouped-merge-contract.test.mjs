import test from 'node:test';
import assert from 'node:assert/strict';
import { mergeGroupedShardOutcomes } from '../router/core.mjs';

const catalog = ['a', 'b', 'c'].map((id, i) => ({
  shard_id: id, provider: ['chatgpt', 'gemini', 'xai'][i],
  generation_id: id.repeat(64), state: 'READY',
}));

function group(shard, text, rank) {
  const occurrence = {
    session_id: shard.shard_id, message_id: String(rank), ordinal: rank,
    provider: 'untrusted', shard_id: 'untrusted', generation_id: 'untrusted',
  };
  return { text, representative: occurrence, occurrence_count: 1, occurrences: [occurrence] };
}

function outcome(shard, texts, candidateCount) {
  return { shard, ok: true, body: {
    generation_id: shard.generation_id, grouping: 'exact_text_v1',
    groups: texts.map((text, i) => group(shard, text, i + 1)),
    candidate_count: candidateCount,
  } };
}

function * permutations(items) {
  if (!items.length) { yield []; return; }
  for (const [i, item] of items.entries()) {
    for (const tail of permutations(items.filter((_, j) => i !== j))) {
      yield [item, ...tail];
    }
  }
}

test('grouped merge agrees with rank-wave model and retains all selected occurrences', () => {
  const options = [[], ['x'], ['y', 'x'], ['x', 'y'], ['x', 'x'], ['X', 'x ']];
  let cases = 0;
  for (const a of options) {
    for (const b of options) {
      for (const c of options) {
        const words = [a, b, c];
        const responses = catalog.map((s, i) => outcome(s, words[i], words[i].length + 2));
        // Independent rank-wave enumeration: no sorting comparator, no grouping helper.
        const byText = new Map();
        for (let r = 0; r < Math.max(...words.map(w => w.length)); r++) {
          for (const [i, s] of catalog.entries()) {
            if (r >= words[i].length) continue;
            const text = words[i][r];
            const occurrence = {
              session_id: s.shard_id, message_id: String(r + 1), ordinal: r + 1,
              provider: s.provider, shard_id: s.shard_id, generation_id: s.generation_id,
            };
            if (!byText.has(text)) byText.set(text, {
              text, representative: occurrence, occurrence_count: 0, occurrences: [],
            });
            const expected = byText.get(text);
            expected.occurrences.push(occurrence);
            expected.occurrence_count++;
          }
        }
        for (const selected of permutations(catalog)) {
          for (const limit of [1, 2, 8]) {
            const groups = [...byText.values()].slice(0, limit);
            const before = structuredClone(responses);
            const actual = mergeGroupedShardOutcomes(selected, responses, limit);
            assert.deepEqual(actual, {
              status: groups.length ? 'FOUND' : 'NO_SIGNAL',
              grouping: 'exact_text_v1', groups,
              candidate_count: words.reduce((n, w) => n + w.length + 2, 0),
              candidate_group_count: words.reduce((n, w) => n + w.length, 0),
              returned_group_count: groups.length,
              queried_shards: selected.map(s => s.shard_id), unavailable_shards: [],
            });
            assert.deepEqual(responses, before);
            cases++;
          }
        }
      }
    }
  }
  assert.equal(cases, 3888);
});

test('grouped accounting retains legacy transport candidate count independently of admitted groups', () => {
  const [a, b, c] = catalog;
  const rejected = outcome(b, ['bad'], 11);
  rejected.body.groups.push(null);
  const stale = outcome(c, ['old'], 13);
  stale.body.generation_id = 'stale';
  const good = outcome(a, ['valid'], 7);
  const unrelated = outcome({ ...c, shard_id: 'outside' }, ['outside'], 17);
  const result = mergeGroupedShardOutcomes([c, b, a], [stale, good, unrelated, rejected], 8);
  assert.equal(result.status, 'PARTIAL');
  assert.equal(result.candidate_count, 48);
  assert.equal(result.candidate_group_count, 1);
  assert.equal(result.returned_group_count, 1);
  assert.deepEqual(result.groups.map(g => g.text), ['valid']);
  assert.deepEqual(result.queried_shards, ['c', 'b', 'a']);
  assert.deepEqual(result.unavailable_shards, [
    { shard_id: 'b', reason: 'GROUP_PAYLOAD_INVALID' },
    { shard_id: 'c', reason: 'STALE_GENERATION' },
  ]);
});

test('grouped merge ignores noninteger candidate counts and uses first matching outcome', () => {
  const [a, b, c] = catalog;
  const result = mergeGroupedShardOutcomes([a, b, c], [
    outcome(a, ['first'], 1.5), outcome(a, ['second'], 2),
    outcome(b, ['b'], '3'), outcome(c, ['c'], undefined),
    { shard: b, ok: false, body: { candidate_count: 99 } },
  ], 8);
  assert.equal(result.candidate_count, 2);
  assert.deepEqual(result.groups.map(g => g.text), ['first', 'b', 'c']);
  assert.equal(result.status, 'FOUND');
});

test('grouped rank ties preserve text and representative fallback order', () => {
  // Canonical generated shard IDs are ASCII. Exercise collation-equal but
  // distinct synthetic IDs at the merge boundary to reach defensive tie rules.
  const left = { ...catalog[0], shard_id: 'é' };
  const right = { ...catalog[1], shard_id: 'e\u0301' };
  assert.notEqual(left.shard_id, right.shard_id);
  assert.equal(left.shard_id.localeCompare(right.shard_id), 0);
  const cases = [
    ['z', 'a', {}, {}, right],
    ['same', 'same', { session_id: 'z' }, { session_id: 'a' }, right],
    ['same', 'same', { session_id: 's', ordinal: 2 }, { session_id: 's', ordinal: 1 }, right],
    ['same', 'same', { message_id: 'z' }, { message_id: 'a' }, right],
    ['same', 'same', { session_id: 's' }, {}, right],
    ['same', 'same', { ordinal: 1 }, {}, right],
    ['same', 'same', { message_id: 'm' }, {}, right],
    ['same', 'same', {}, {}, left],
  ];
  for (const [leftText, rightText, leftRep, rightRep, winner] of cases) {
    const responses = [
      outcome(left, [leftText], 1),
      outcome(right, [rightText], 1),
    ];
    responses[0].body.groups[0].representative = leftRep;
    responses[1].body.groups[0].representative = rightRep;
    const result = mergeGroupedShardOutcomes([left, right], responses, 8);
    assert.equal(result.groups[0].representative.shard_id, winner.shard_id);
    assert.equal(result.candidate_group_count, 2);
    assert.equal(result.groups.reduce((n, g) => n + g.occurrence_count, 0), 2);
  }
});
