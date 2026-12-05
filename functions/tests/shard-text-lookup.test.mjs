import test from 'node:test';
import assert from 'node:assert/strict';
import { buildTextLookupCall } from '../shard/core.mjs';
import { makeShardHandler } from '../shard/handler.mjs';

const generation = 'a'.repeat(64);
const hash = 'b'.repeat(64);
const token = 'synthetic-shard-token';
const input = { generation_id: generation, text_hashes: [hash], limit: 256 };

test('bounded hash lookup binds existing READY generation and parameters', () => {
  assert.deepEqual(buildTextLookupCall(input), {
    text: 'SELECT session_search.lookup_generation_texts_v1($1,$2::text[],$3) AS result',
    values: [generation, [hash], 256],
  });
  for (const invalid of [
    {...input, generation_id: null}, {...input, text_hashes: []},
    {...input, text_hashes: [hash, hash]}, {...input, text_hashes: ['x']},
    {...input, text_hashes: Array.from({length:51}, (_,i)=>i.toString(16).padStart(64,'0'))},
    {...input, limit: 257}, {...input, limit: 0}, {...input, query: 'unexpected'},
  ]) assert.throws(()=>buildTextLookupCall(invalid));
});

test('existing shard authorization and generation witness cover lookup', async () => {
  let calls = 0;
  let observed = generation;
  const shard = makeShardHandler(async () => {
    calls++;
    return {status:'OK',generation_id:observed,counts:{[hash]:1},groups:[],truncated:true};
  }, {authToken:token});
  const request = (body, auth = true) => new Request('https://shard.test/text-lookup', {
    method:'POST', headers:{'content-type':'application/json', ...(auth?{authorization:'Bearer '+token}:{})},
    body:JSON.stringify(body),
  });
  assert.equal((await shard.fetch(request(input,false))).status,401);
  assert.equal((await shard.fetch(request({...input,text_hashes:[]}))).status,400);
  assert.equal(calls,0);
  const ok=await shard.fetch(request(input));
  assert.equal(ok.status,200);
  assert.equal((await ok.json()).generation_binding,'router_pinned_v1');
  observed='c'.repeat(64);
  assert.equal((await shard.fetch(request(input))).status,503);
});

test('optional worker credential authorizes only existing text lookup', async () => {
  const lookupToken = 'synthetic-worker-reader-'.repeat(2);
  let calls = 0;
  const shard = makeShardHandler(async () => {
    calls++;
    return {status:'OK',generation_id:generation,counts:{[hash]:1},groups:[],truncated:true};
  }, {authToken:token, lookupToken});
  function request(path, bearer, body = input) {
    return new Request('https://shard.test'+path, {
      method:'POST', headers:{authorization:'Bearer '+bearer,'content-type':'application/json'},
      body:JSON.stringify(body),
    });
  }
  for (const path of ['/search','/session-read']) {
    assert.equal((await shard.fetch(request(path,lookupToken))).status,401);
  }
  assert.equal((await shard.fetch(request('/text-lookup','incorrect'))).status,401);
  assert.equal(calls,0);
  assert.equal((await shard.fetch(request('/text-lookup',lookupToken))).status,200);
  assert.equal((await shard.fetch(request('/text-lookup',token))).status,200);
  assert.equal(calls,2);
  const oldShard = makeShardHandler(async()=>assert.fail('unconfigured token'),{authToken:token});
  assert.equal((await oldShard.fetch(request('/text-lookup',lookupToken))).status,401);
  assert.throws(()=>makeShardHandler(()=>{}, {authToken:token,lookupToken:''}),/LOOKUP_TOKEN_INVALID/);
  assert.throws(()=>makeShardHandler(()=>{}, {authToken:token,lookupToken:token}),/LOOKUP_TOKEN_INVALID/);
});
