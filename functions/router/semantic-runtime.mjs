// Explicit opt-in; existing lexical runtime remains unchanged when disabled.
import { validateSemanticLimits } from './core.mjs';
import { makeSemanticSearch, makeBoundSemanticSearch } from './semantic-transport.mjs';
import { makeSemanticJournal } from './semantic-journal.mjs';

function integer(env, key, fallback) {
  const value = env[key];
  if (value === undefined) return fallback;
  if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value))) {
    throw new Error('SEMANTIC_RUNTIME_CONFIG');
  }
  return Number(value);
}

export function semanticRuntimeFromEnv(env, feedbackQuery, catalog) {
  const enabled = env.SESSION_SEARCH_SEMANTIC_ENABLED;
  if (enabled === undefined || enabled === 'false') return {};
  if (enabled !== 'true') throw new Error('SEMANTIC_RUNTIME_CONFIG');
  if (typeof feedbackQuery !== 'function') throw new Error('SEMANTIC_FEEDBACK_REQUIRED');
  const semanticLimits = validateSemanticLimits({
    maxResults: integer(env, 'SESSION_SEARCH_SEMANTIC_MAX_RESULTS', 20),
    maxQueryChars: integer(env, 'SESSION_SEARCH_SEMANTIC_MAX_QUERY_CHARS', 512),
  });
  const semanticTimeoutMs = integer(env, 'SESSION_SEARCH_SEMANTIC_TIMEOUT_MS', 30000);
  const semanticJournalTimeoutMs = integer(env, 'SESSION_SEARCH_SEMANTIC_JOURNAL_TIMEOUT_MS', 5000);
  if ([semanticTimeoutMs, semanticJournalTimeoutMs].some(ms => ms < 1 || ms > 120000)) {
    throw new Error('SEMANTIC_RUNTIME_CONFIG');
  }
  const transport = {
    endpoint: env.SESSION_SEARCH_SEMANTIC_ENDPOINT,
    token: env.SESSION_SEARCH_SEMANTIC_TOKEN,
  };
  const rosterSha = env.SESSION_SEARCH_SEMANTIC_ROSTER_SHA256;
  return {
    semanticLimits, semanticTimeoutMs, semanticJournalTimeoutMs,
    semanticSearch: rosterSha === undefined ? makeSemanticSearch(transport)
      : makeBoundSemanticSearch({ ...transport, rosterSha, catalog }),
    semanticJournal: makeSemanticJournal(feedbackQuery),
  };
}
