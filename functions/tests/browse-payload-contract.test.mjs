import test from 'node:test';
import assert from 'node:assert/strict';
import { makeSessionBrowser } from '../router/session-browse.mjs';

const generation = 'a'.repeat(64);
const shard = { shard_id: 'synthetic-0001', provider: 'synthetic', state: 'READY',
  generation_id: generation, url: 'https://shard.invalid/search' };
const identity = { session_id: 'fixture', shard_id: shard.shard_id, generation_id: generation };
const input = { ...identity, limit: 2, max_chars: 4 };
const pos = (ordinal, message_id, offset = 0) => ({ ordinal, message_id, offset });
const row = (ordinal, message_id, text, offset = 0, total = Array.from(text).length) => ({
  ordinal, message_id, text, text_offset: offset, text_total_chars: total,
  complete_message: offset + Array.from(text).length === total,
});
const page = (overrides = {}) => ({
  ...identity, provider: shard.provider, generation_binding: 'router_pinned_v1',
  status: 'OK', session_coverage: 'COMPLETE_EXPOSED_CONVERSATION',
  has_more: false, messages: [row(0, 'a', '🍵β')], next_position: null, ...overrides,
});
function browser(respond) {
  return makeSessionBrowser({
    catalog: [shard], shardAuthToken: 'synthetic', shardTimeoutMs: 1000,
    telemetry: { withDispatch: (_context, _shard, headers, dispatch) => dispatch(headers) },
    fetchImpl: async (_url, init) => Response.json(respond(JSON.parse(init.body))),
  });
}
async function checkBlocked(payload, reason, request = input) {
  const result = await browser(() => payload)(request);
  assert.deepEqual(result, {
    status: 'BLOCKED', ...identity, messages: [], has_more: null,
    next_cursor: request.cursor ?? null, coverage_complete: false,
    queried_shards: [shard.shard_id], unavailable_shards: [{ shard_id: shard.shard_id, reason }],
  });
}

test('payload envelope validates identity before shape and preserves exact rejection reason', async () => {
  for (const [payload, reason] of [
    [null, 'PINNING_NOT_CONFIRMED'],
    [page({ generation_binding: undefined, generation_id: 'b'.repeat(64) }), 'PINNING_NOT_CONFIRMED'],
    [page({ generation_id: 'b'.repeat(64), shard_id: 'other' }), 'STALE_GENERATION'],
    [page({ shard_id: 'other', provider: 'other' }), 'SHARD_ID_MISMATCH'],
    [page({ provider: 'other', session_id: 'other' }), 'PROVIDER_MISMATCH'],
    [page({ session_id: 'other', status: 'ERROR' }), 'SESSION_ID_MISMATCH'],
    [page({ status: 'ERROR' }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ has_more: 1 }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ session_coverage: null }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ session_coverage: '' }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ messages: null }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ messages: [row(0, 'a', 'a'), row(1, 'b', 'b'), row(2, 'c', 'c')] }), 'BROWSE_PAYLOAD_INVALID'],
  ]) await checkBlocked(payload, reason);
});

test('payload validates message shape, order, and continuation independently', async () => {
  const valid = row(0, 'a', '🍵β');
  const unfinished = row(0, 'a', 'x', 0, 3);
  for (const message of [
    null, 2, { ...valid, ordinal: -1 }, { ...valid, text: null },
    { ...valid, text_total_chars: 1.5 }, { ...valid, text_total_chars: -1 },
    { ...valid, complete_message: 'true' }, { ...valid, text_offset: 1 },
    { ...valid, complete_message: false },
  ]) await checkBlocked(page({ messages: [message] }), 'BROWSE_PAYLOAD_INVALID');
  // Each invariant is false in isolation, not only in combination.
  await checkBlocked(page({ messages: [row(0, 'a', 'x', 1, 2)] }), 'BROWSE_PAYLOAD_INVALID');
  await checkBlocked(page({ messages: [{ ...unfinished, complete_message: true }] }), 'BROWSE_PAYLOAD_INVALID');
  for (const [payload, reason] of [
    [page({ messages: [unfinished, row(1, 'b', 'y')] }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ messages: [row(1, 'b', 'y'), valid] }), 'NONADVANCING_CURSOR'],
    [page({ messages: [valid, valid] }), 'NONADVANCING_CURSOR'],
    [page({ messages: [row(0, 'a', '🍵βγδε')] }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ messages: [unfinished] }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ next_position: pos(0, 'a') }), 'BROWSE_PAYLOAD_INVALID'],
    [page({ has_more: true, messages: [], next_position: pos(0, 'a') }), 'NONADVANCING_CURSOR'],
    [page({ has_more: true, next_position: null }), 'NONADVANCING_CURSOR'],
    [page({ has_more: true, next_position: pos(0, null) }), 'NONADVANCING_CURSOR'],
    [page({ has_more: true, next_position: pos(1, 'b') }), 'NONADVANCING_CURSOR'],
  ]) await checkBlocked(payload, reason);
});

test('synthetic pages reconstruct Unicode text and preserve message identity at sparse and equal ordinals', async () => {
  const messages = [
    { ordinal: 2, message_id: 'a', chars: [...'🍵βγ'] },
    { ordinal: 2, message_id: 'b', chars: [] },
    { ordinal: 5, message_id: 'c', chars: [...'same'] },
    { ordinal: 8, message_id: 'd', chars: [...'same'] },
  ];
  let cases = 0;
  for (const limit of [1, 2, 4]) {
    for (const max_chars of [1, 2, 3, 4, 9]) {
      for (const session_coverage of ['PARTIAL_SESSION_SLICE', 'COMPLETE_EXPOSED_CONVERSATION']) {
        let index = 0;
        let offset = 0;
        let expectedPosition = pos(0, null);
        const read = browser((request) => {
          assert.deepEqual(pos(request.ordinal, request.message_id, request.offset), expectedPosition);
          const rows = [];
          let remaining = max_chars;
          let next_position = null;
          while (index < messages.length && rows.length < limit) {
            const m = messages[index];
            if (remaining === 0 && m.chars.length > offset) break;
            const chars = m.chars.slice(offset, offset + remaining);
            const fragment = row(m.ordinal, m.message_id, chars.join(''), offset, m.chars.length);
            rows.push(fragment);
            remaining -= chars.length;
            offset += chars.length;
            next_position = pos(m.ordinal, m.message_id, fragment.complete_message ? 0 : offset);
            if (!fragment.complete_message) break;
            index++;
            offset = 0;
          }
          expectedPosition = next_position;
          return page({ session_coverage, messages: rows, has_more: index < messages.length,
            next_position: index < messages.length ? next_position : null });
        });
        let cursor = null;
        const observed = new Map();
        for (let step = 0; step < 20; step++) {
          const result = await read({ ...input, limit, max_chars, cursor });
          assert.equal(result.status, 'OK');
          assert.equal(result.coverage_complete,
            !result.has_more && session_coverage === 'COMPLETE_EXPOSED_CONVERSATION');
          assert.ok(result.messages.length <= limit);
          assert.ok(result.messages.reduce((n, m) => n + [...m.text].length, 0) <= max_chars);
          for (const m of result.messages) {
            assert.equal(m.text_offset, [...(observed.get(m.message_id) ?? '')].length);
            observed.set(m.message_id, (observed.get(m.message_id) ?? '') + m.text);
          }
          if (!result.has_more) { assert.equal(result.next_cursor, null); break; }
          assert.notEqual(result.next_cursor, cursor);
          cursor = result.next_cursor;
        }
        assert.equal(index, messages.length);
        assert.deepEqual([...observed], messages.map(m => [m.message_id, m.chars.join('')]));
        cases++;
      }
    }
  }
  assert.equal(cases, 30);
});
