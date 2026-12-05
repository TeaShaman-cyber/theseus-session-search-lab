// Resolve only a trusted indexed occurrence, using the existing pinned reader.
import { createHash } from 'node:crypto';

const SHA = /^[0-9a-f]{64}$/;
function requireSource(ok, code) {
  if (!ok) throw new Error('SEMANTIC_SOURCE_' + code);
}

function boundedString(value, max) {
  return typeof value === 'string' && value.length > 0 && value.length <= max;
}

function checkLocator(value) {
  requireSource(value && boundedString(value.shard_id, 256)
    && boundedString(value.session_id, 512) && boundedString(value.message_id, 512)
    && typeof value.generation_id === 'string' && SHA.test(value.generation_id)
    && typeof value.text_sha === 'string' && SHA.test(value.text_sha)
    && Number.isInteger(value.ordinal) && value.ordinal >= 0 && value.ordinal <= 2147483647,
  'LOCATOR');
}

function checkPage(page, locator) {
  requireSource(page?.status === 'OK' && page.generation_binding === 'router_pinned_v1'
    && page.shard_id === locator.shard_id && page.session_id === locator.session_id
    && page.generation_id === locator.generation_id && page.unavailable_shards?.length === 0
    && Array.isArray(page.messages) && page.messages.length === 1,
  'UNAVAILABLE');
  return page.messages[0];
}

function occurrence(page, message) {
  requireSource(boundedString(page.provider, 128) && boundedString(page.session_coverage, 128)
    && (page.session_title === null || typeof page.session_title === 'string')
    && boundedString(message.role, 128) && ['dialogue', 'evidence'].includes(message.search_class)
    && (message.create_time === null || Number.isFinite(message.create_time)), 'METADATA');
  return {
    shard_id: page.shard_id, generation_id: page.generation_id, session_id: page.session_id,
    message_id: message.message_id, ordinal: message.ordinal, provider: page.provider,
    session_title: page.session_title, session_coverage: page.session_coverage,
    role: message.role, search_class: message.search_class, create_time: message.create_time,
  };
}

function checkSegment(message, offset, total) {
  requireSource(typeof message.text === 'string' && Number.isSafeInteger(message.text_total_chars)
    && message.text_total_chars >= 0 && message.text_offset === offset
    && (total === null || message.text_total_chars === total), 'SEGMENT');
  const end = offset + Array.from(message.text).length;
  requireSource(end <= message.text_total_chars
    && message.complete_message === (end === message.text_total_chars)
    && (end > offset || message.complete_message), 'SEGMENT');
  return end;
}

export function validateSemanticEvidenceLimits({
  pageChars = 16000, maxBytes = 1048576, maxPages = 128,
} = {}) {
  requireSource(Number.isInteger(pageChars)
    && pageChars >= 1 && pageChars <= 100000 && Number.isSafeInteger(maxBytes)
    && maxBytes >= 1 && maxBytes <= 1048576 && Number.isInteger(maxPages)
    && maxPages >= 1 && maxPages <= 1024, 'CONFIG');
  return { pageChars, maxBytes, maxPages };
}

// One reader belongs to one admitted semantic request, never to the router.
export function makeSemanticEvidenceReader(browse, limits) {
  requireSource(typeof browse === 'function', 'CONFIG');
  const { pageChars, maxBytes, maxPages } = validateSemanticEvidenceLimits(limits);
  let pages = 0;
  let bytes = 0;
  let busy = false;
  let closed = false;

  async function read(locator, { signal, requestContext }) {
    checkLocator(locator);
    const base = { shard_id: locator.shard_id, generation_id: locator.generation_id,
      session_id: locator.session_id, limit: 1, max_chars: pageChars };
    const seen = new Set();
    const parts = [];
    let cursor = null;
    let offset = 0;
    let total = null;
    let source = null;
    while (true) {
      requireSource(!signal?.aborted, 'ABORTED');
      requireSource(pages < maxPages && bytes < maxBytes, 'BUDGET');
      pages++;
      const page = await browse({ ...base, ...(cursor ? { cursor } : { start_ordinal: locator.ordinal }) }, requestContext);
      requireSource(!signal?.aborted, 'ABORTED');
      const message = checkPage(page, locator);
      requireSource(message.ordinal === locator.ordinal && boundedString(message.message_id, 512)
        && typeof message.text === 'string', 'IDENTITY');
      bytes += Buffer.byteLength(message.text, 'utf8');
      requireSource(bytes <= maxBytes, 'BUDGET');
      if (message.message_id === locator.message_id) {
        const current = occurrence(page, message);
        requireSource(source === null || JSON.stringify(current) === JSON.stringify(source), 'METADATA');
        source = current;
        offset = checkSegment(message, offset, total);
        total = message.text_total_chars;
        parts.push(message.text);
        if (message.complete_message) {
          const text = parts.join('');
          requireSource(createHash('sha256').update(text, 'utf8').digest('hex') === locator.text_sha, 'DIGEST');
          return { text, occurrence: source };
        }
      } else {
        // The pinned browser orders same-ordinal messages by UTF-8 message ID.
        requireSource(source === null && Buffer.compare(Buffer.from(message.message_id),
          Buffer.from(locator.message_id)) < 0, 'IDENTITY');
      }
      requireSource(page.has_more === true && boundedString(page.next_cursor, 4096)
        && !seen.has(page.next_cursor), 'CURSOR');
      cursor = page.next_cursor;
      seen.add(cursor);
    }
  }

  return async (locator, options = {}) => {
    requireSource(!options.signal?.aborted, 'ABORTED');
    requireSource(!closed, 'CLOSED');
    requireSource(!busy, 'BUSY');
    busy = true;
    try {
      return await read(locator, options);
    } catch (error) {
      closed = true;
      throw error;
    } finally {
      busy = false;
    }
  };
}
