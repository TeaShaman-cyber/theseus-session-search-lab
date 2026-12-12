// Logical source for the separately authorized indexing worker.
// All physical endpoints come from the trusted catalog, never from a caller.
import { boundedResponse } from './semantic-transport.mjs';
import { mergeSourceReply } from './maxsim-direct.mjs';

const SHA = /^[0-9a-f]{64}$/;
const PROVIDER = /^[a-z0-9]{1,128}$/;
const MAX_INPUT = 8192;
const MAX_REPLY = 400000;
const fields = ['plan_sha256','shard_id','provider','generation_id','text_hashes'];
const isSha = value => typeof value === 'string' && SHA.test(value);

function reply(value, status) {
  return Response.json(value, {status, headers: {'cache-control':'no-store'}});
}

function valid(input) {
  return input !== null && typeof input === 'object' && !Array.isArray(input)
    && Object.keys(input).length === fields.length && fields.every(k=>Object.hasOwn(input,k))
    && isSha(input.plan_sha256) && isSha(input.generation_id)
    && typeof input.provider === 'string' && PROVIDER.test(input.provider)
    && typeof input.shard_id === 'string'
    && new RegExp('^'+input.provider+'-[0-9]{4}$').test(input.shard_id)
    && Array.isArray(input.text_hashes) && input.text_hashes.length >= 1
    && input.text_hashes.length <= 50 && input.text_hashes.every(isSha)
    && new Set(input.text_hashes).size === input.text_hashes.length;
}

export function makeIndexSourceAuthorizer(query) {
  if(typeof query !== 'function') throw new Error('INDEX_SOURCE_CONFIG');
  return async (input, signal) => {
    const rows = await query(
      'SELECT semantic_refresh.authorize_index_source_v1($1,$2,$3,$4,$5::text[]) AS allowed',
      [input.plan_sha256,input.shard_id,input.provider,input.generation_id,input.text_hashes],
      {fetchOptions:{signal}},
    );
    return Array.isArray(rows) && rows.length === 1 && rows[0]?.allowed === true;
  };
}

export function makeIndexSource({catalog, shardAuthToken, authorize, fetchImpl=fetch, timeoutMs=15000}) {
  if(!Array.isArray(catalog) || typeof authorize !== 'function'
    || typeof shardAuthToken !== 'string' || !shardAuthToken
    || !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 25000) {
    throw new Error('INDEX_SOURCE_CONFIG');
  }
  return async request => {
    let input;
    try {
      input = await boundedResponse(new Response(request.body,{headers:request.headers}),MAX_INPUT);
      if(!valid(input)) throw new Error('INDEX_SOURCE_INPUT');
    } catch {
      return reply({error:'INDEX_SOURCE_INPUT'},400);
    }
    const matches=catalog.filter(row=>row.shard_id===input.shard_id);
    const target=matches[0];
    if(matches.length!==1 || target.state!=='READY' || target.provider!==input.provider
       || target.generation_id!==input.generation_id) {
      return reply({error:'INDEX_SOURCE_STALE'},409);
    }
    try {
      const url=new URL(target.url);
      if(url.protocol!=='https:' || url.username || url.password || url.search || url.hash
         || (url.port && url.port!=='443') || !url.pathname.endsWith('/search')) {
        throw new Error('INDEX_SOURCE_CONFIG');
      }
      url.pathname=url.pathname.replace(/\/search$/,'/text-lookup');
      const signal=AbortSignal.timeout(timeoutMs);
      if(await authorize(input,signal)!==true) return reply({error:'INDEX_SOURCE_DENIED'},403);
      const response=await fetchImpl(url,{
        method:'POST',redirect:'error',signal,
        headers:{authorization:'Bearer '+shardAuthToken,'content-type':'application/json'},
        body:JSON.stringify({generation_id:input.generation_id,text_hashes:input.text_hashes,limit:256}),
      });
      const body=await boundedResponse(response,MAX_REPLY);
      const keys=input.text_hashes;
      const results=new Map(keys.map(key=>[key,{count:0,text:null,occurrences:[]}]));
      // Indexing returns no session/message IDs. The complete-group byte
      // budget already bounds their size; serving retains its own ID limit.
      mergeSourceReply(results,keys,target,body,new Set(),{maxIdLength:262144});
      if(!body.groups.length || keys.some(key=>results.get(key).count<1)) {
        throw new Error('INDEX_SOURCE_UNAVAILABLE');
      }
      const pin={shard_id:target.shard_id,provider:target.provider,generation_id:target.generation_id};
      return reply({...pin,status:'OK',plan_sha256:input.plan_sha256,counts:body.counts,
        groups:body.groups.map(group=>({text_sha:group.text_sha,text:group.text,
          occurrences:group.occurrences.map(()=>pin)})),truncated:body.truncated},200);
    } catch {
      return reply({error:'INDEX_SOURCE_UNAVAILABLE'},503);
    }
  };
}

// Runtime opt-in is separate from semantic serving and feedback.
export function indexSourceRuntimeFromEnv(env,catalog,shardAuthToken,queryFactory) {
  const enabled=env.SESSION_SEARCH_INDEX_SOURCE_ENABLED;
  if(enabled===undefined || enabled==='false') return {};
  if(enabled!=='true') throw new Error('INDEX_SOURCE_CONFIG');
  const database=env.SESSION_SEARCH_INDEX_SOURCE_DATABASE_URL;
  const token=env.SESSION_SEARCH_INDEX_SOURCE_TOKEN;
  const databaseName=env.SESSION_SEARCH_MAXSIM_METADATA_DATABASE;
  try {
    const url=new URL(database);
    if(!['postgresql:','postgres:'].includes(url.protocol)
      || url.username!=='session_search_index_source_reader' || !url.password
      || typeof databaseName!=='string' || !/^[a-zA-Z0-9_][a-zA-Z0-9_-]{0,62}$/.test(databaseName)
      || url.pathname!=='/'+databaseName || url.hash
      || !/^ep-[a-z0-9-]+(?:\.[a-z0-9-]+)+\.neon\.tech$/.test(url.hostname)
      || (url.port && url.port!=='5432')
      || typeof token!=='string' || !/^[!-~]{32,512}$/.test(token)
      || token===shardAuthToken || token===env.SESSION_SEARCH_ROUTER_AUTH_TOKEN) {
      throw new Error('INDEX_SOURCE_CONFIG');
    }
  } catch {
    throw new Error('INDEX_SOURCE_CONFIG');
  }
  return {indexSourceToken:token,indexSource:makeIndexSource({
    catalog,shardAuthToken,authorize:makeIndexSourceAuthorizer(queryFactory(database)),
  })};
}
