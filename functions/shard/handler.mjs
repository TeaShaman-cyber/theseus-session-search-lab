import { hasValidBearerToken } from '../auth.mjs';
import { createNoopTelemetry } from '../telemetry.mjs';
import { buildGroupedSearchCall, buildSearchCall, buildSessionBrowseCall, buildTextLookupCall } from './core.mjs';

function buildDefaultSearchCall(input = {}) {
  // Missing result_shape is the rolling-upgrade compatibility contract for older routers.
  // Current routers always send grouped_v1 explicitly.
  const resultShape = input.result_shape ?? 'flat_v1';
  if (resultShape === 'flat_v1') {
    if (Object.prototype.hasOwnProperty.call(input, 'candidate_budget')) {
      throw new Error('CANDIDATE_BUDGET_REQUIRES_GROUPED_RESULT');
    }
    if (input.grouping != null) throw new Error('GROUPING_CONTROL_INVALID');
    const { result_shape: _shape, ...flatInput } = input;
    return buildSearchCall(flatInput);
  }
  if (resultShape !== 'grouped_v1') throw new Error('RESULT_SHAPE_OUT_OF_BOUNDS');
  if (input.grouping != null && input.grouping !== 'exact_text_v1') {
    throw new Error('GROUPING_OUT_OF_BOUNDS');
  }
  const { result_shape: _shape, grouping: _grouping, ...groupedInput } = input;
  return buildGroupedSearchCall(groupedInput);
}


// Only fixed protocol codes from local call construction are public.
const PUBLIC_VALIDATION_CODES = [
  'GENERATION_OUT_OF_BOUNDS',
  'QUERY_OUT_OF_BOUNDS',
  'SCOPES_OUT_OF_BOUNDS',
  'LIMIT_OUT_OF_BOUNDS',
  'SEARCH_MODE_OUT_OF_BOUNDS',
  'SESSION_OUT_OF_BOUNDS',
  'TIME_OUT_OF_BOUNDS',
  'TIME_BOUNDS_INVERTED',
  'CANDIDATE_BUDGET_OUT_OF_BOUNDS',
  'RESULT_SHAPE_OUT_OF_BOUNDS',
  'GROUPING_OUT_OF_BOUNDS',
  'CANDIDATE_BUDGET_REQUIRES_GROUPED_RESULT',
  'GROUPING_CONTROL_INVALID',
  'ORDINAL_OUT_OF_BOUNDS',
  'MESSAGE_OUT_OF_BOUNDS',
  'OFFSET_OUT_OF_BOUNDS',
  'CHAR_BUDGET_OUT_OF_BOUNDS',
  'TEXT_LOOKUP_INVALID',
];

function prepareCall(input, route) {
  try {
    return { call: route === 'browse' ? buildSessionBrowseCall(input)
      : route === 'lookup' ? buildTextLookupCall(input) : buildDefaultSearchCall(input) };
  } catch (error) {
    const publicCode = PUBLIC_VALIDATION_CODES.find(code => code === error?.message);
    if (!publicCode) throw error;
    return { validationError: publicCode };
  }
}

function json(value, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8' },
  });
}

function routeFor(request, url) {
  if (request.method === 'GET' && url.pathname === '/health') return 'health';
  if (request.method === 'POST' && url.pathname === '/search') return 'search';
  if (request.method === 'POST' && url.pathname === '/session-read') return 'browse';
  if (request.method === 'POST' && url.pathname === '/text-lookup') return 'lookup';
  return 'not_found';
}

export function makeShardHandler(executeSearch, { telemetry = createNoopTelemetry(), authToken, lookupToken } = {}) {
  if (typeof authToken !== 'string' || authToken.length === 0) {
    throw new Error('HTTP_AUTH_TOKEN_MISSING');
  }
  if (lookupToken !== undefined && (typeof lookupToken !== 'string'
      || !/^[!-~]{32,512}$/.test(lookupToken) || lookupToken === authToken)) {
    throw new Error('LOOKUP_TOKEN_INVALID');
  }

  return {
    async fetch(request) {
      const url = new URL(request.url);
      return telemetry.withRequest(request, routeFor(request, url), async (observation) => {
        if (request.method === 'GET' && url.pathname === '/health') {
          observation.setResult({ resultStatus: 'OK' });
          return json({ status: 'OK', service: 'session-search-shard' });
        }
        if (request.method !== 'POST' || !['/search', '/session-read', '/text-lookup'].includes(url.pathname)) {
          observation.setErrorClass('not_found');
          return json({ error: 'NOT_FOUND' }, 404);
        }
        if (!hasValidBearerToken(request, authToken)
            && !(url.pathname === '/text-lookup' && lookupToken !== undefined
              && hasValidBearerToken(request, lookupToken))) {
          observation.setErrorClass('unauthorized');
          return json({ error: 'UNAUTHORIZED' }, 401);
        }
        try {
          const input = await request.json();
          const browse = url.pathname === '/session-read';
          const lookup = url.pathname === '/text-lookup';
          const { call, validationError } = prepareCall(input, routeFor(request, url));
          if (validationError) {
            observation.setErrorClass('validation');
            return json({ error: validationError }, 400);
          }
          const pinned = browse || lookup || Object.prototype.hasOwnProperty.call(input, 'generation_id');
          const result = await observation.withDatabaseCall(() => executeSearch(call));
          if (pinned && result?.generation_id !== input.generation_id) {
            throw new Error('PINNED_GENERATION_MISMATCH');
          }
          if (lookup && result?.status !== 'OK') throw new Error('PINNED_LOOKUP_MISMATCH');
          if (browse && (result?.status !== 'OK' || result.session_id !== input.session_id)) {
            throw new Error('PINNED_SESSION_MISMATCH');
          }
          observation.setResult({
            resultStatus: result?.status,
            provider: result?.provider,
            shardId: result?.shard_id,
            generationId: result?.generation_id,
          });
          return json(pinned ? { ...result, generation_binding: 'router_pinned_v1' } : result);
        } catch (error) {
          observation.setErrorClass('upstream');
          console.error(JSON.stringify({
            event: 'session_search_shard_query_failed',
            name: String(error?.name ?? 'Error'),
            code: String(error?.code ?? ''),
          }));
          return json({ error: 'QUERY_FAILED' }, 503);
        }
      });
    },
  };
}
