import test from 'node:test';
import assert from 'node:assert/strict';
import { validateSessionBrowseInput } from '../router/session-browse.mjs';

const generation = 'a'.repeat(64);
const identity = { session_id: 'branch:1', shard_id: 'chatgpt-0001', generation_id: generation };
const encode = (overrides = {}) => Buffer.from(JSON.stringify({
  v: 1, s: identity.session_id, shard: identity.shard_id, g: generation,
  o: 5, mid: 'm5', offset: 2, ...overrides,
})).toString('base64url');

test('browse input defaults and inclusive bounds preserve exact identities', () => {
  assert.deepEqual(validateSessionBrowseInput(identity), {
    ...identity, limit: 20, max_chars: 16000, cursor: null,
    position: { ordinal: 0, message_id: null, offset: 0 },
  });
  for (const [limit, max_chars, start_ordinal] of [[1, 1, 0], [100, 100000, 2147483647]]) {
    const ids = { ...identity, session_id: 's'.repeat(512), shard_id: 'x'.repeat(256) };
    assert.deepEqual(validateSessionBrowseInput({ ...ids, limit, max_chars, start_ordinal }), {
      ...ids, limit, max_chars, cursor: null,
      position: { ordinal: start_ordinal, message_id: null, offset: 0 },
    });
  }
  assert.deepEqual(validateSessionBrowseInput({
    ...identity, limit: null, max_chars: null, start_ordinal: null, cursor: null,
  }), validateSessionBrowseInput(identity));
});

test('browse rejects malformed shapes, unknown fields and out-of-bounds identities', () => {
  for (const input of [null, [], false, 1, 'bad', { ...identity, query: 'secret' }]) {
    assert.throws(() => validateSessionBrowseInput(input), { message: 'BROWSE_INPUT_INVALID' });
  }
  assert.throws(() => validateSessionBrowseInput(), { message: 'SESSION_OUT_OF_BOUNDS' });
  for (const [field, badValues, message] of [
    ['session_id', [null, 5, '', 'x'.repeat(513)], 'SESSION_OUT_OF_BOUNDS'],
    ['shard_id', [null, 5, '', 'x'.repeat(257)], 'SHARD_OUT_OF_BOUNDS'],
    ['generation_id', [null, 5, 'a'.repeat(63), 'A'.repeat(64), 'z'.repeat(64)], 'GENERATION_OUT_OF_BOUNDS'],
  ]) {
    for (const value of badValues) {
      assert.throws(() => validateSessionBrowseInput({ ...identity, [field]: value }), { message });
    }
  }
});

test('browse rejects invalid pagination bounds without coercion', () => {
  for (const [field, badValues, message] of [
    ['limit', [0, -1, 101, 1.5, '1', NaN, Infinity], 'LIMIT_OUT_OF_BOUNDS'],
    ['max_chars', [0, -1, 100001, 1.5, '1', NaN, Infinity], 'CHAR_BUDGET_OUT_OF_BOUNDS'],
    ['start_ordinal', [-1, 2147483648, 1.5, '1', NaN, Infinity], 'ORDINAL_OUT_OF_BOUNDS'],
  ]) {
    for (const value of badValues) {
      assert.throws(() => validateSessionBrowseInput({ ...identity, [field]: value }), { message });
    }
  }
});

test('cursor carries exact pinned position, not authority', () => {
  const cursor = encode();
  assert.deepEqual(validateSessionBrowseInput({ ...identity, cursor, start_ordinal: null }), {
    ...identity, limit: 20, max_chars: 16000, cursor,
    position: { ordinal: 5, message_id: 'm5', offset: 2 },
  });
  for (const [overrides, message] of [
    [{ s: 'another' }, 'CURSOR_SESSION_MISMATCH'],
    [{ shard: 'another' }, 'CURSOR_SHARD_MISMATCH'],
    [{ g: 'b'.repeat(64) }, 'STALE_GENERATION'],
  ]) {
    assert.throws(() => validateSessionBrowseInput({ ...identity, cursor: encode(overrides) }), { message });
  }
  assert.throws(() => validateSessionBrowseInput({ ...identity, cursor, start_ordinal: 0 }),
    { message: 'CURSOR_AND_START_CONFLICT' });
});

test('cursor rejects malformed payloads and invalid positions', () => {
  for (const value of [
    0, '', '!', 'x'.repeat(4097), 'ZGVm',
    Buffer.from('[]').toString('base64url'),
    encode({ extra: true }), encode({ v: 2 }), encode({ s: 3 }), encode({ shard: 3 }), encode({ g: 3 }),
    encode({ o: -1 }), encode({ o: 2147483648 }), encode({ o: 1.5 }),
    encode({ mid: '' }), encode({ mid: 3 }), encode({ mid: 'x'.repeat(513) }),
    encode({ offset: -1 }), encode({ offset: 2147483648 }), encode({ offset: 1.5 }),
    encode({ mid: null, offset: 1 }),
  ]) {
    assert.throws(() => validateSessionBrowseInput({ ...identity, cursor: value }), { message: 'CURSOR_INVALID' });
  }
  const cursor = encode({ o: 2147483647, mid: null, offset: 0 });
  assert.deepEqual(validateSessionBrowseInput({ ...identity, cursor }).position,
    { ordinal: 2147483647, message_id: null, offset: 0 });
});

test('error precedence stays stable when several fields are invalid', () => {
  for (const [input, message] of [
    [{ session_id: '', query: 'x' }, 'BROWSE_INPUT_INVALID'],
    [{ ...identity, session_id: '', shard_id: '' }, 'SESSION_OUT_OF_BOUNDS'],
    [{ ...identity, shard_id: '', generation_id: '' }, 'SHARD_OUT_OF_BOUNDS'],
    [{ ...identity, generation_id: '', limit: 0 }, 'GENERATION_OUT_OF_BOUNDS'],
    [{ ...identity, limit: 0, max_chars: 0 }, 'LIMIT_OUT_OF_BOUNDS'],
    [{ ...identity, max_chars: 0, start_ordinal: -1 }, 'CHAR_BUDGET_OUT_OF_BOUNDS'],
    [{ ...identity, start_ordinal: -1, cursor: '!' }, 'ORDINAL_OUT_OF_BOUNDS'],
    [{ ...identity, start_ordinal: 0, cursor: '!' }, 'CURSOR_AND_START_CONFLICT'],
    [{ ...identity, cursor: encode({ s: 'other', shard: 'other', g: 'b'.repeat(64) }) }, 'CURSOR_SESSION_MISMATCH'],
    [{ ...identity, cursor: encode({ shard: 'other', g: 'b'.repeat(64) }) }, 'CURSOR_SHARD_MISMATCH'],
  ]) {
    assert.throws(() => validateSessionBrowseInput(input), { message });
  }
});
