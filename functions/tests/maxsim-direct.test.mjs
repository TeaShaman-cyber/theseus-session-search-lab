import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { makeDirectSearch } from '../router/maxsim-direct.mjs';

const recipe = 'deepvk/USER2-small@23f65b34cf7632032061f5cc66c14714e6d4cee4:fp32:512:mean:l2:v1';
const windowRecipe = recipe.replace(/:v1$/, ':full-windows:overlap32:v1');
const ref = 'a'.repeat(32);
const signal = new AbortController().signal;
const vector = [1, ...Array(383).fill(0)];
const sha = value => createHash('sha256').update(value).digest('hex');
const key = sha('synthetic');
const generation = 'b'.repeat(64);
const bytes = Buffer.alloc(1536);
bytes.writeFloatLE(1);
const matrixSha = sha(bytes);
const id = 'f97bc528-3210-5449-a56f-e2538f587ef9';
const payload = { recipe: windowRecipe, text_sha:key, token_count:4, matrix_sha:matrixSha, generations:[generation] };
const locator = { text_sha:key, shard_id:'s', generation_id:'c'.repeat(64), session_id:'x', message_id:'m', ordinal:0 };
const ready = {status:'READY',generation,distinct:1,coverage:'PARTIAL_PROJECTION',
  shards:[{shard_id:'s',generation_id:locator.generation_id}]};
const catalog = [{shard_id:'s',generation_id:locator.generation_id,provider:'chatgpt',state:'READY',url:'https://shard.test/search'}];
const endpoint = 'https://embed.test/v1/embeddings';
const collection = 'https://qdrant.test/collections/demo';
const lookup = {status:'OK',generation_binding:'router_pinned_v1',generation_id:locator.generation_id,
  shard_id:'s',provider:'chatgpt',counts:{[key]:1},locators:[locator],truncated:false};
function fixture(change = {}, qualified = ready, sources = catalog) {
  const calls = [];
  const replies = {
    [endpoint]: {recipe,vectors:[vector]},
    [collection+'/points/query?consistency=all']: {status:'ok',result:{points:[{id,payload,score:1}]}},
    [collection+'/points?consistency=all']: {status:'ok',result:[{id,payload,vector:[vector]}]},
    'https://shard.test/text-lookup': lookup,
    ...change,
  };
  const search = makeDirectSearch({embeddingEndpoint:endpoint,embeddingToken:'t'.repeat(32),collectionUrl:collection,
    readKey:'synthetic-reader',ready:qualified,catalog:sources,shardAuthToken:'synthetic-shard-token',
    fetchImpl:async (url,init) => {
      calls.push({url:String(url),init});
      assert.ok(Object.hasOwn(replies,String(url)),'unexpected endpoint (no metadata or scroll)');
      return Response.json(replies[String(url)]);
    }});
  return {search,calls};
}
const context={requestRef:ref,signal,readEvidence:async value=>{
  assert.deepEqual(value,locator);
  return {text:'synthetic',occurrence:{message_id:'m'}};
}};

test('direct search uses top-K and source lookup only, with existing evidence reader', async () => {
  const {search,calls}=fixture();
  const result=await search({query:'synthetic',limit:1},context);
  assert.equal(result.request_ref,ref);
  assert.equal(result.status,'FOUND');
  assert.equal(result.coverage,'PARTIAL_PROJECTION');
  assert.equal(result.indexed_distinct,1);
  assert.equal(result.groups[0].text,'synthetic');
  assert.deepEqual(result.groups[0].winning_window,{start:0,end:4});
  assert.equal(result.groups[0].representative.score,1);
  assert.equal(calls.length,4);
  assert.ok(calls.every(c=>c.init.redirect==='error'));
  assert.deepEqual(JSON.parse(calls.find(c=>c.url.includes('/points/query')).init.body).filter,
    {must:[{key:'generations',match:{value:generation}}]});
  const read=calls.find(c=>c.url.endsWith('/text-lookup'));
  assert.deepEqual(JSON.parse(read.init.body),{generation_id:locator.generation_id,text_hashes:[key],limit:256});
  assert.equal(read.init.headers.authorization,'Bearer synthetic-shard-token');
});

test('missing source, wrong score, corrupt matrix and stale point fail closed', async () => {
  for(const change of [
    {'https://shard.test/text-lookup':{...lookup,counts:{[key]:0},locators:[]}},
    {'https://shard.test/text-lookup':{...lookup,generation_id:'f'.repeat(64)}},
    {[collection+'/points/query?consistency=all']:{status:'ok',result:{points:[{id,payload,score:.5}]}}},
    {[collection+'/points?consistency=all']:{status:'ok',result:[{id,payload,vector:[[0,1,...Array(382).fill(0)]]}]}},
    {[collection+'/points/query?consistency=all']:{status:'ok',result:{points:[{id,payload:{...payload,generations:['wrong']},score:1}]}}},
    {[collection+'/points/query?consistency=all']:{status:'ok',result:{points:[]}}},
  ]) await assert.rejects(fixture(change).search({query:'synthetic',limit:1},context),/MAXSIM_DIRECT_/);
});

test('source lookup truncation is explicit and no incomplete group is returned', async () => {
  const {search}=fixture({'https://shard.test/text-lookup':{...lookup,
    counts:{[key]:257},locators:Array.from({length:256},(_,i)=>({...locator,message_id:'m'+i})),truncated:true}});
  const result=await search({query:'synthetic',limit:1},{...context,readEvidence:async()=>assert.fail('incomplete group')});
  assert.equal(result.status,'TRUNCATED');
  assert.equal(result.output_truncated,true);
  assert.deepEqual(result.groups,[]);
});

test('new generation membership can be appended without changing pinned vector identity', async()=>{
  const {search}=fixture({[collection+'/points?consistency=all']:{status:'ok',result:[
    {id,payload:{...payload,generations:[generation,'next']},vector:[vector]}]}});
  assert.equal((await search({query:'synthetic',limit:1},context)).status,'FOUND');
});

test('second window agrees with fixed independent Python FP32 digest', async () => {
  const p={...payload,token_count:506,matrix_sha:'e62326f1e7331bb2662c649f36b9ddf4411e20eb0e5a9c629166813164af9917'};
  const row={id,payload:p};
  const {search}=fixture({
    [collection+'/points/query?consistency=all']:{status:'ok',result:{points:[{...row,score:1}]}},
    [collection+'/points?consistency=all']:{status:'ok',result:[{...row,vector:[[0,1,...Array(382).fill(0)],vector]}]},
  });
  const result=await search({query:'synthetic',limit:1},context);
  assert.deepEqual(result.groups[0].winning_window,{start:473,end:506});
});

test('wrong READY source pin and unsupported complete coverage fail before serving',()=>{
  assert.throws(()=>fixture({}, {...ready,shards:[{...ready.shards[0],generation_id:'d'.repeat(64)}]}),/MAXSIM_DIRECT_/);
  assert.throws(()=>fixture({}, {...ready,coverage:'COMPLETE_PROJECTION'},[...catalog,
    {...catalog[0],shard_id:'another'}]),/MAXSIM_DIRECT_/);
});
