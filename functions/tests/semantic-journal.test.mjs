import test from 'node:test';
import assert from 'node:assert/strict';
import { makeSemanticJournal } from '../router/semantic-journal.mjs';

const ref = 'a'.repeat(32);
function store() {
  const rows = new Map();
  return { rows, async query(text, values) {
    const [key, status] = values;
    if (text.startsWith('INSERT INTO session_feedback.semantic_requests_v1')) {
      if (rows.has(key)) return [];
      rows.set(key, 'ADMITTED');
      return [{ request_ref: key }];
    }
    if (text.startsWith('UPDATE session_feedback.semantic_requests_v1')) {
      if (rows.get(key) !== 'ADMITTED') return [];
      rows.set(key, status);
      return [{ request_ref: key }];
    }
    if (text.startsWith('SELECT status FROM session_feedback.semantic_requests_v1')) {
      return rows.has(key) ? [{ status: rows.get(key) }] : [];
    }
    assert.fail('unexpected SQL');
  }};
}

test('admission must precede terminal commit; exact terminal replay is idempotent', async () => {
  const db = store();
  const journal = makeSemanticJournal(db.query);
  await assert.rejects(journal.finish(ref, 'FOUND'), /SEMANTIC_JOURNAL_CONFLICT/);
  await journal.admit(ref);
  assert.equal(db.rows.get(ref), 'ADMITTED');
  await assert.rejects(journal.admit(ref), /SEMANTIC_JOURNAL_CONFLICT/);
  await journal.finish(ref, 'FOUND');
  await journal.finish(ref, 'FOUND');
  await assert.rejects(journal.finish(ref, 'FAILED'), /SEMANTIC_JOURNAL_CONFLICT/);
  assert.equal(db.rows.get(ref), 'FOUND');
});

test('readback is required after writes and storage errors are sanitized', async () => {
  const journal = makeSemanticJournal(async sql => sql.startsWith('SELECT') ? [] : [{request_ref: ref}]);
  await assert.rejects(journal.admit(ref), /SEMANTIC_JOURNAL_CONFLICT/);
  const unavailable = makeSemanticJournal(async () => { throw new Error('private database details'); });
  await assert.rejects(unavailable.admit(ref), e => e.message === 'SEMANTIC_JOURNAL_UNAVAILABLE');
});

test('invalid request references and statuses are refused before SQL', async () => {
  const journal = makeSemanticJournal(() => assert.fail('unexpected query'));
  await assert.rejects(journal.admit('private data'), /SEMANTIC_JOURNAL_INPUT/);
  await assert.rejects(journal.finish(ref, 'ADMITTED'), /SEMANTIC_JOURNAL_INPUT/);
});
