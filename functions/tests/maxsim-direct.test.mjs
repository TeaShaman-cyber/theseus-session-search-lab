import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { makeDirectCandidates, bindingDigest } from '../router/maxsim-direct.mjs';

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
const uuid = createHash('sha1').update(Buffer.from('6ba7b8119dad11d180b400c04fd430c8','hex'))
  .update(windowRecipe + '\0' + key).digest().subarray(0,16);
uuid[6] = (uuid[6] & 15) | 80; uuid[8] = (uuid[8] & 63) | 128;
const hex = uuid.toString('hex');
const id = [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
const payload = { recipe: windowRecipe, text_sha:key, token_count:4, matrix_sha:matrixSha, generations:[generation] };
const locator = { text_sha:key, shard_id:'s', generation_id:'c'.repeat(64), session_id:'x', message_id:'m', ordinal:0 };
const roster = { status:'BOUND', maxsim_generation:generation, occurrence_count:1, roster_sha256:'d'.repeat(64),
  accepted_set_sha256:'e'.repeat(64), by_text_sha:{[key]:[locator]},
  neon_shards:[{shard_id:'s',provider:'chatgpt',generation_id:locator.generation_id,source_manifest_sha256:'f'.repeat(64)}] };
const manifest = { generation, recipe:windowRecipe, manifest_sha:'1'.repeat(64),
  source:{distinct:1,occurrences:1,accepted_set_sha256:roster.accepted_set_sha256},
  rows:[{text_sha:key,token_count:4,matrix_sha:matrixSha}] };
const binding = {manifest,ready:{status:'READY',generation,manifest_sha:manifest.manifest_sha},roster};
const endpoint = 'https://embed.test/v1/embeddings';
const collection = 'https://qdrant.test/collections/demo';
function fixture(change = {}, qualified = binding) {
  const pin = bindingDigest(qualified);
  const responses = [
    {config:{metadata:{['theseus_binding_'+pin]:qualified},params:{replication_factor:1,write_consistency_factor:1,
      vectors:{size:384,distance:'Dot',multivector_config:{comparator:'max_sim'}}}},payload_schema:{generations:{data_type:'keyword'}}},
    {points:[{id,payload}],next_page_offset:null},
    {points:[{id,payload,score:1}]},
    [{id,payload,vector:[vector]}],
  ];
  const calls = [];
  const search = makeDirectCandidates({embeddingEndpoint:endpoint,embeddingToken:'t'.repeat(32),collectionUrl:collection,
    readKey:'synthetic-reader',bindingSha:pin,rosterSha:roster.roster_sha256,
    fetchImpl:async (url,init) => {
      calls.push({url:String(url),init});
      if(String(url)===endpoint) return Response.json({recipe,vectors:[vector]});
      const index=calls.filter(c=>c.url!==endpoint).length-1;
      return Response.json({status:'ok',result:change[index] ?? responses[index]});
    }});
  return {search,calls};
}
test('direct candidate path reuses encoder and verifies a complete selected matrix', async () => {
  const {search,calls}=fixture();
  const result=await search({query:'synthetic',limit:1},{requestRef:ref,signal});
  assert.equal(result.request_ref,ref);
  assert.deepEqual(result.candidates,[{text_sha:key,score:1,winning_window:{start:0,end:4},locators:[locator]}]);
  assert.equal(calls.length,5);
  assert.ok(calls.every(c=>c.init.signal===signal && c.init.redirect==='error'));
});
test('refuses missing membership, altered binding, wrong score and corrupt selected matrix', async () => {
  for(const change of [
    {0:{config:{metadata:{}}}},
    {1:{points:[],next_page_offset:null}},
    {2:{points:[{id,payload,score:.5}]}},
    {3:[{id,payload,vector:[[0,1,...Array(382).fill(0)]]}]},
  ]) {
    await assert.rejects(fixture(change).search({query:'synthetic',limit:1},{requestRef:ref,signal}),/MAXSIM_DIRECT_/);
  }
});

test('direct result uses the existing bound source reader, not another evidence path', async () => {
  const {makeBoundCandidateSearch}=await import('../router/semantic-transport.mjs');
  const {search}=fixture();
  const catalog=[{shard_id:'s',provider:'chatgpt',generation_id:locator.generation_id,state:'READY'}];
  const bound=makeBoundCandidateSearch({search,rosterSha:roster.roster_sha256,catalog});
  const result=await bound({query:'synthetic',limit:1},{requestRef:ref,signal,readEvidence:async value=>{
    assert.deepEqual(value,locator);
    return {text:'synthetic',occurrence:{message_id:'m'}};
  }});
  assert.equal(result.status,'FOUND');
  assert.equal(result.feedback_required,true);
  assert.equal(result.groups[0].text,'synthetic');
  assert.equal(result.groups[0].representative.score,1);
});

test('refuses duplicate membership, mismatched selected payload and malformed config', async()=>{
  for(const change of [
    {1:{points:[{id,payload},{id,payload}],next_page_offset:null}},
    {1:{points:[{id,payload:{...payload,generations:['wrong']}}],next_page_offset:null}},
    {3:[{id,payload:{...payload,generations:[generation,'other']},vector:[vector]}]},
  ]) await assert.rejects(fixture(change).search({query:'synthetic',limit:1},{requestRef:ref,signal}),/MAXSIM_DIRECT_/);
  assert.throws(()=>makeDirectCandidates({embeddingEndpoint:'https://user:pass@embed.test/v1/embeddings'}),/MAXSIM_DIRECT_CONFIG/);
});

test('zero token rows are rejected before membership or inference', async () => {
  const invalid=structuredClone(binding);
  invalid.manifest.rows[0].token_count=0;
  const {search,calls}=fixture({},invalid);
  await assert.rejects(search({query:'synthetic',limit:1},{requestRef:ref,signal}),/MAXSIM_DIRECT_WINDOWS/);
  assert.equal(calls.length,1);
});

test('membership continuation permits an empty terminal page and rejects bad continuation', async () => {
  const first={points:[{id,payload}],next_page_offset:id};
  const good=fixture({1:first,2:{points:[],next_page_offset:null},3:{points:[{id,payload,score:1}]},4:[{id,payload,vector:[vector]}]});
  assert.equal((await good.search({query:'synthetic',limit:1},{requestRef:ref,signal})).candidates.length,1);
  assert.equal(JSON.parse(good.calls[2].init.body).offset,id);
  for (const second of [{points:[{id,payload}],next_page_offset:null},{points:[],next_page_offset:id}]) {
    const bad=fixture({1:first,2:second});
    await assert.rejects(bad.search({query:'synthetic',limit:1},{requestRef:ref,signal}),/MAXSIM_DIRECT_MEMBERSHIP/);
  }
  const missing=fixture({1:{points:[],next_page_offset:id}});
  await assert.rejects(missing.search({query:'synthetic',limit:1},{requestRef:ref,signal}),/MAXSIM_DIRECT_MEMBERSHIP/);
});

// Fixed reference values generated by Python hashlib/uuid/struct and canonical JSON.
test('Python reference pin, UUID and second winning window agree', async () => {
  const multi=structuredClone(binding);
  multi.manifest.rows[0].token_count=506;
  multi.manifest.rows[0].matrix_sha='e62326f1e7331bb2662c649f36b9ddf4411e20eb0e5a9c629166813164af9917';
  assert.equal(bindingDigest(multi),'33589f80792f23b497a66f6e6a95e51268c28f18f96c1536e95b41baa9d14a0f');
  assert.equal(id,'f97bc528-3210-5449-a56f-e2538f587ef9');
  const p={...payload,token_count:506,matrix_sha:'e62326f1e7331bb2662c649f36b9ddf4411e20eb0e5a9c629166813164af9917'};
  const row={id:'f97bc528-3210-5449-a56f-e2538f587ef9',payload:p};
  const {search}=fixture({1:{points:[row],next_page_offset:null},2:{points:[{...row,score:1}]},
    3:[{...row,vector:[[0,1,...Array(382).fill(0)],vector]}]},multi);
  const result=await search({query:'synthetic',limit:1},{requestRef:ref,signal});
  assert.deepEqual(result.candidates[0].winning_window,{start:473,end:506});
  assert.equal(result.candidates[0].score,1);
});
