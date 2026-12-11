import { createTelemetryFromEnv } from '../telemetry.mjs';
import { createSemanticEventsFromEnv } from '../semantic-events.mjs';
import { makeRouterHandler } from './handler.mjs';
import { indexSourceRuntimeFromEnv } from './index-source.mjs';
import { semanticRuntimeFromEnv } from './semantic-runtime.mjs';
import { applySourceSnapshotOverlay, applySourceWatermarkOverlay } from './core.mjs';
import { neon } from '@neondatabase/serverless';
import { assertFeedbackDatabaseUrl, makeFeedbackReader, makeFeedbackWriter } from './feedback.mjs';

const rawCatalog = process.env.SESSION_SEARCH_CATALOG;
const authToken = process.env.SESSION_SEARCH_ROUTER_AUTH_TOKEN;
const shardAuthToken = process.env.SESSION_SEARCH_SHARD_AUTH_TOKEN;
const resultShape = process.env.SESSION_SEARCH_RESULT_SHAPE ?? 'grouped_v1';
const rawSourceWatermarks = process.env.SESSION_SEARCH_SOURCE_WATERMARKS ?? null;
const rawSourceSnapshots = process.env.SESSION_SEARCH_SOURCE_SNAPSHOTS ?? null;

if (!rawCatalog) throw new Error('SESSION_SEARCH_CATALOG_MISSING');
if (!authToken) throw new Error('SESSION_SEARCH_ROUTER_AUTH_TOKEN_MISSING');
if (!shardAuthToken) throw new Error('SESSION_SEARCH_SHARD_AUTH_TOKEN_MISSING');

let catalog;
try {
  catalog = JSON.parse(rawCatalog);
} catch {
  throw new Error('SESSION_SEARCH_CATALOG_INVALID');
}
if (!Array.isArray(catalog) || catalog.length < 1) {
  throw new Error('SESSION_SEARCH_CATALOG_EMPTY');
}
catalog = applySourceWatermarkOverlay(catalog, rawSourceWatermarks);
catalog = applySourceSnapshotOverlay(catalog, rawSourceSnapshots);

const ROUTER_TELEMETRY_FLUSH_TIMEOUT_MS = 1000;

const semanticEvents = createSemanticEventsFromEnv();

const telemetry = createTelemetryFromEnv({
  serviceName: 'session-search-router',
  flushTimeoutMs: ROUTER_TELEMETRY_FLUSH_TIMEOUT_MS,
  semanticEvents,
});

// No server↔App synchronization: the App writes only to its separate issue232 DB.
const feedbackDatabaseUrl = process.env.SESSION_SEARCH_FEEDBACK_DATABASE_URL;
let feedbackWriter = null;
let feedbackReader = null;
let feedbackQuery = null;
if (feedbackDatabaseUrl) {
  assertFeedbackDatabaseUrl(feedbackDatabaseUrl);
  const sql = neon(feedbackDatabaseUrl);
  feedbackQuery = sql.query.bind(sql);
  feedbackWriter = makeFeedbackWriter(feedbackQuery);
  feedbackReader = makeFeedbackReader(feedbackQuery);
}

export default makeRouterHandler({
  catalog,
  telemetry,
  authToken,
  shardAuthToken,
  feedbackWriter,
  feedbackReader,
  resultShape,
  ...semanticRuntimeFromEnv(process.env, feedbackQuery, catalog),
  ...indexSourceRuntimeFromEnv(process.env,catalog,shardAuthToken, url => {
    const sql = neon(url);
    return sql.query.bind(sql);
  }),
});
