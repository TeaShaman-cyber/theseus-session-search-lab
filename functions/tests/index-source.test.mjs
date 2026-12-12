import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { makeRouterHandler } from '../router/handler.mjs';
import { makeIndexSource, makeIndexSourceAuthorizer } from '../router/index-source.mjs';

const plan = 'a'.repeat(64);
const gen = 'b'.repeat(64);
const key = createHash('sha256').update('synthetic').digest('hex');
const app = 'synthetic-app-token';
const shard = 'synthetic-shard-token';
const worker = 'synthetic-index-worker-token-with-length';
const pin = {shard_id:'future-0001', provider:'future', generation_id:gen};
const catalog = [{...pin,state:'READY',url:'https://shard.test/search'}];
const input = {...pin,plan_sha256:plan,text_hashes:[key]};
const occurrence = {...pin,session_id:'s',message_id:'m',ordinal:0,
  session_title:'private fixture title',session_coverage:'COMPLETE_EXPOSED_CONVERSATION',
  role:'user',search_class:'dialogue',create_time:null};
const body = {...pin,status:'OK',generation_binding:'router_pinned_v1',
  counts:{[key]:1},groups:[{text_sha:key,text:'synthetic',occurrences:[occurrence]}],truncated:false};
function fixture({allowed=true, response=body, sources=catalog, enabled=true,telemetry}={}) {
  const calls = [];
  const authorize = async value => {
    calls.push({type:'authorization',value});
    return allowed && JSON.stringify(value) === JSON.stringify(input);
  };
  const fetchImpl = async (url, init) => {
    calls.push({type:'shard',url:String(url),init});
    return Response.json(response);
  };
  const opts = enabled ? {indexSourceToken:worker,indexSource:makeIndexSource({
    catalog:sources,shardAuthToken:shard,authorize,fetchImpl,
  })} : {};
  const handler = makeRouterHandler({catalog:sources,authToken:app,shardAuthToken:shard,telemetry,...opts});
  const request = (value=input,token=worker,path='/index-source') => handler.fetch(new Request('https://router.test'+path,{
    method:'POST',headers:{authorization:'Bearer '+token,'content-type':'application/json'},
    body:JSON.stringify(value),
  }));
  return {calls,request};
}

test('disabled and unrelated credentials never dispatch index-source', async () => {
  const off=fixture({enabled:false});
  assert.equal((await off.request()).status,404);
  assert.equal(off.calls.length,0);
  const on=fixture();
  for(const token of [app,shard,'wrong']) assert.equal((await on.request(input,token)).status,401);
  assert.equal((await on.request({},worker,'/mcp')).status,401);
  assert.equal(on.calls.length,0);
});

test('one logical source uses exact approved pin and minimizes original reply', async () => {
  const {request,calls}=fixture();
  const response=await request();
  assert.equal(response.status,200);
  const result=await response.json();
  assert.deepEqual(result,{...pin,status:'OK',plan_sha256:plan,counts:{[key]:1},
    groups:[{text_sha:key,text:'synthetic',occurrences:[pin]}],truncated:false});
  assert.deepEqual(calls.map(c=>c.type),['authorization','shard']);
  assert.equal(calls[1].url,'https://shard.test/text-lookup');
  assert.equal(calls[1].init.redirect,'error');
  assert.deepEqual(JSON.parse(calls[1].init.body),{generation_id:gen,text_hashes:[key],limit:256});
});

test('unapproved keys, stale catalog and extra request fields fail closed', async () => {
  const denied=fixture({allowed:false});
  assert.equal((await denied.request()).status,403);
  assert.deepEqual(denied.calls.map(c=>c.type),['authorization']);
  const stale=fixture({sources:[{...catalog[0],generation_id:'c'.repeat(64)}]});
  assert.equal((await stale.request()).status,409);
  assert.equal(stale.calls.length,0);
  const malformed=fixture();
  assert.equal((await malformed.request({...input,url:'https://elsewhere.test/'})).status,400);
  assert.equal((await malformed.request({...input,text_hashes:[key,key]})).status,400);
  assert.equal(malformed.calls.length,0);
});

test('wrong source content and empty returned groups do not leave router', async () => {
  for(const response of [
    {...body,groups:[{...body.groups[0],text:'different'}]},
    {...body,groups:[],truncated:true},
    {...body,generation_id:'c'.repeat(64)},
  ]) {
    const {request}=fixture({response});
    const result=await request();
    assert.equal(result.status,503);
    assert.deepEqual(await result.json(),{error:'INDEX_SOURCE_UNAVAILABLE'});
  }
});

test('authorizer invokes fixed narrow read capability with exact parameters', async () => {
  const calls=[];
  const authorize=makeIndexSourceAuthorizer(async (sql, params)=>{
    calls.push({sql,params}); return [{allowed:true}];
  });
  assert.equal(await authorize(input,new AbortController().signal),true);
  assert.deepEqual(calls,[{sql:'SELECT semantic_refresh.authorize_index_source_v1($1,$2,$3,$4,$5::text[]) AS allowed',
    params:[plan,pin.shard_id,pin.provider,gen,[key]]}]);
  assert.equal(await makeIndexSourceAuthorizer(async()=>[{allowed:'true'}])(input),false);
});

test('runtime is disabled by default and uses a separate restricted database identity', async () => {
  const {indexSourceRuntimeFromEnv}=await import('../router/index-source.mjs');
  const db='postgresql://session_search_index_source_reader:synthetic@ep-test.c-7.us-east-2.aws.neon.tech/feedback_issue232?sslmode=require';
  const env={SESSION_SEARCH_INDEX_SOURCE_ENABLED:'true',SESSION_SEARCH_INDEX_SOURCE_TOKEN:worker,
    SESSION_SEARCH_INDEX_SOURCE_DATABASE_URL:db,SESSION_SEARCH_MAXSIM_METADATA_DATABASE:'feedback_issue232'};
  assert.deepEqual(indexSourceRuntimeFromEnv({},catalog,shard,()=>assert.fail('disabled')), {});
  const result=indexSourceRuntimeFromEnv(env,catalog,shard,uri=>{
    assert.equal(uri,db);return async()=>[{allowed:true}];
  });
  assert.equal(result.indexSourceToken,worker);
  assert.equal(typeof result.indexSource,'function');
  const alternate=db.replace('feedback_issue232','metadata_only');
  assert.equal(typeof indexSourceRuntimeFromEnv({...env,
    SESSION_SEARCH_INDEX_SOURCE_DATABASE_URL:alternate,SESSION_SEARCH_MAXSIM_METADATA_DATABASE:'metadata_only'},
    catalog,shard,()=>async()=>[{allowed:true}]).indexSource,'function');

  for(const uri of [db.replace('session_search_index_source_reader','feedback_sync_issue232'),
    db.replace('feedback_issue232','neondb'),db.replace('.neon.tech','.invalid')]) {
    assert.throws(()=>indexSourceRuntimeFromEnv({...env,SESSION_SEARCH_INDEX_SOURCE_DATABASE_URL:uri},
      catalog,shard,()=>assert.fail('invalid config')), /INDEX_SOURCE_CONFIG/);
  }
});


test('indexing accepts source IDs preserved by the accepted projection', async () => {
  for (const size of [512,513,4096]) {
    const response={...body,groups:[{...body.groups[0],occurrences:[
      {...occurrence,message_id:'m'.repeat(size),session_id:'s'.repeat(size)}
    ]}]};
    const result=await fixture({response}).request();
    assert.equal(result.status,200);
    assert.deepEqual((await result.json()).groups[0].occurrences,[pin]);
  }
});

test('index source exports its own route without original content', async t => {
  const {InMemorySpanExporter}=await import('@opentelemetry/sdk-trace');
  const {InMemoryMetricExporter,AggregationTemporality}=await import('@opentelemetry/sdk-metrics');
  const {createTelemetryRuntime}=await import('../telemetry.mjs');
  const spanExporter=new InMemorySpanExporter();
  const metricExporter=new InMemoryMetricExporter(AggregationTemporality.CUMULATIVE);
  const telemetry=createTelemetryRuntime({serviceName:'synthetic',traceExporter:spanExporter,metricExporter});
  t.after(()=>telemetry.shutdown());
  assert.equal((await fixture({telemetry}).request()).status,200);
  const span=spanExporter.getFinishedSpans().find(s=>s.name==='session_search.index_source');
  assert.equal(span?.attributes['session_search.route'],'index_source');
  const counter=metricExporter.getMetrics().at(-1).scopeMetrics.flatMap(s=>s.metrics)
    .find(m=>m.descriptor.name==='session_search_requests');
  assert.equal(counter.dataPoints[0].attributes.route,'index_source');
  assert.equal(JSON.stringify(span.attributes).includes('private fixture title'),false);
});
