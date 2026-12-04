// Dedicated feedback-domain pilot accounting; never persist query or evidence.
const TABLE = 'session_feedback.semantic_requests_v1';
const REF = /^[0-9a-f]{32}$/;
const TERMINAL = new Set(['FOUND', 'NO_SIGNAL', 'TRUNCATED', 'FAILED']);

export function makeSemanticJournal(query) {
  if (typeof query !== 'function') throw new Error('SEMANTIC_JOURNAL_QUERY');
  function check(ref, status) {
    if (typeof ref !== 'string' || !REF.test(ref) || !TERMINAL.has(status)) {
      throw new Error('SEMANTIC_JOURNAL_INPUT');
    }
  }
  async function execute(text, values) {
    try {
      return await query(text, values);
    } catch {
      throw new Error('SEMANTIC_JOURNAL_UNAVAILABLE');
    }
  }
  async function verify(ref, status) {
    const rows = await execute('SELECT status FROM ' + TABLE + ' WHERE request_ref=$1', [ref]);
    if (rows?.length !== 1 || rows[0].status !== status) {
      throw new Error('SEMANTIC_JOURNAL_CONFLICT');
    }
  }
  return {
    async admit(ref) {
      check(ref, 'FAILED');
      const inserted = await execute(
        'INSERT INTO ' + TABLE + ' (request_ref,status) VALUES ($1,\'ADMITTED\') ' +
          'ON CONFLICT (request_ref) DO NOTHING RETURNING request_ref', [ref]);
      // Reusing a request identity must not dispatch the backend twice.
      if (inserted?.length !== 1 || inserted[0].request_ref !== ref) {
        throw new Error('SEMANTIC_JOURNAL_CONFLICT');
      }
      await verify(ref, 'ADMITTED');
    },
    async finish(ref, status) {
      check(ref, status);
      await execute('UPDATE ' + TABLE + ' SET status=$2, terminal_at=clock_timestamp() ' +
        'WHERE request_ref=$1 AND status=\'ADMITTED\'', [ref, status]);
      // Exact terminal replay is safe; a different state is never overwritten.
      await verify(ref, status);
    },
  };
}
