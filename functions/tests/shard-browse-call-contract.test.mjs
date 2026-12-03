import test from 'node:test';
import assert from 'node:assert/strict';
import { buildSessionBrowseCall } from '../shard/core.mjs';

const identity = { generation_id: 'a'.repeat(64), session_id: 'fixture' };
const sql = 'SELECT session_search.read_generation_session_v1($1,$2,$3,$4,$5,$6,$7) AS result';

test('browse call binds generation and all arguments with exact defaults and inclusive bounds', () => {
  for (const ordinal of [undefined, null, 0, 2147483647]) {
    for (const message_id of [undefined, null, 'm', 'm'.repeat(512)]) {
      for (const offset of [undefined, null, 0, 2147483647]) {
        if (offset > 0 && message_id == null) continue;
        for (const limit of [undefined, null, 1, 100]) {
          for (const max_chars of [undefined, null, 1, 100000]) {
            const input = { ...identity, ordinal, message_id, offset, limit, max_chars };
            const before = structuredClone(input);
            assert.deepEqual(buildSessionBrowseCall(input), {
              text: sql,
              values: [identity.generation_id, identity.session_id, ordinal ?? 0,
                message_id ?? null, offset ?? 0, limit ?? 20, max_chars ?? 16000],
            });
            assert.deepEqual(input, before);
          }
        }
      }
    }
  }
  assert.deepEqual(buildSessionBrowseCall(identity), {
    text: sql, values: [identity.generation_id, identity.session_id, 0, null, 0, 20, 16000],
  });
  const session_id = 's'.repeat(512);
  assert.equal(buildSessionBrowseCall({ ...identity, session_id }).values[1], session_id);
});

test('browse call rejects each invalid argument independently', () => {
  const cases = [
    ['generation_id', [undefined, null, 12, '', 'A'.repeat(64), 'a'.repeat(63), 'a'.repeat(65)], 'GENERATION_OUT_OF_BOUNDS'],
    ['session_id', [undefined, null, 12, '', 's'.repeat(513)], 'SESSION_OUT_OF_BOUNDS'],
    ['ordinal', [-1, 2147483648, 1.5, '1', NaN, Infinity], 'ORDINAL_OUT_OF_BOUNDS'],
    ['message_id', [12, '', 'm'.repeat(513)], 'MESSAGE_OUT_OF_BOUNDS'],
    ['offset', [-1, 2147483648, 1.5, '1', NaN, Infinity], 'OFFSET_OUT_OF_BOUNDS'],
    ['limit', [0, -1, 101, 1.5, '1', NaN], 'LIMIT_OUT_OF_BOUNDS'],
    ['max_chars', [0, -1, 100001, 1.5, '1', NaN], 'CHAR_BUDGET_OUT_OF_BOUNDS'],
  ];
  for (const [field, values, reason] of cases) {
    for (const value of values) {
      const input = { ...identity, message_id: 'm', [field]: value };
      assert.throws(() => buildSessionBrowseCall(input), { name: 'Error', message: reason }, field);
    }
  }
  for (const message_id of [null, undefined]) {
    assert.throws(() => buildSessionBrowseCall({ ...identity, message_id, offset: 1 }),
      { message: 'OFFSET_OUT_OF_BOUNDS' });
  }
  assert.throws(() => buildSessionBrowseCall(), { message: 'GENERATION_OUT_OF_BOUNDS' });
});

test('browse call keeps validation precedence across multiple invalid fields', () => {
  const cases = [
    ['generation_id', '', 'GENERATION_OUT_OF_BOUNDS'],
    ['session_id', '', 'SESSION_OUT_OF_BOUNDS'],
    ['ordinal', -1, 'ORDINAL_OUT_OF_BOUNDS'],
    ['message_id', '', 'MESSAGE_OUT_OF_BOUNDS'],
    ['offset', -1, 'OFFSET_OUT_OF_BOUNDS'],
    ['limit', 0, 'LIMIT_OUT_OF_BOUNDS'],
    ['max_chars', 0, 'CHAR_BUDGET_OUT_OF_BOUNDS'],
  ];
  for (let i = 0; i < cases.length; i++) {
    for (let j = i + 1; j < cases.length; j++) {
      const [a, av, reason] = cases[i];
      const [b, bv] = cases[j];
      assert.throws(() => buildSessionBrowseCall({ ...identity, [a]: av, [b]: bv }),
        { message: reason });
    }
  }
});
