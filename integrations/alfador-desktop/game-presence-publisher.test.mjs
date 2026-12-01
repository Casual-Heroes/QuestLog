import test from 'node:test';
import assert from 'node:assert/strict';
import { GamePresencePublisher, MANIFEST, PRESENCE } from './game-presence-publisher.mjs';
const schema = 'questlog.desktop-presence.v1';
const observation = {gameKey:'wow-forever',processInstance:'a'.repeat(32),running:true};
function setup({sharing=true, enabled=true}={}) {
  const calls=[];let clock=0;let fail=false;
  const publisher = new GamePresencePublisher({now:()=>clock, request:async(method,path,body)=>{
    calls.push({method,path,body});
    if(method==='GET' && path===MANIFEST)return {schema,enabled};
    if(method==='GET')return {schema,enabled:true,sharing_enabled:sharing,next_sequence:7,consent_url:'/alfador-tracker/presence/connection/'};
    if(fail){fail=false;throw new Error('network_failure');}
    return {schema,accepted:true};
  }});
  return {publisher,calls,advance:n=>clock+=n,fail:()=>fail=true};
}
test('private observation sharing is not presence publishing permission',async()=>{
  const {publisher,calls}=setup({sharing:false});await publisher.connect();
  assert.equal(await publisher.observe(observation),false);
  assert.equal(calls.filter(c=>c.method==='POST').length,0);
});
test('operator disable prevents observation ingress',async()=>{
  const {publisher,calls}=setup({enabled:false});await publisher.connect();
  assert.equal(await publisher.observe(observation),false);assert.equal(calls.length,1);
});
test('existing game variant is mapped without guessing a generic wow process',async()=>{
  const {publisher,calls}=setup();await publisher.connect();
  assert.equal(await publisher.observe({...observation,gameKey:'wow'}),false);
  await publisher.observe(observation);
  const body=calls.at(-1).body;assert.equal(body.game_key,'wow_forever');
  assert.equal(body.sequence,7);assert.equal(body.process_instance,observation.processInstance);
  assert.deepEqual(Object.keys(body).sort(),['schema','game_key','process_instance','running','sequence'].sort());
});
test('heartbeats throttle and real exits are sent immediately',async()=>{
  const {publisher,calls,advance}=setup();await publisher.connect();await publisher.observe(observation);
  advance(15_000);assert.equal(await publisher.observe(observation),false);
  advance(15_000);await publisher.observe(observation);
  await publisher.observe({...observation,running:false});
  const posts=calls.filter(c=>c.method==='POST');assert.equal(posts.length,3);
  assert.equal(posts.at(-1).body.running,false);
});
test('network retries reuse the same sequence and payload',async()=>{
  const {publisher,calls,fail}=setup();await publisher.connect();fail();
  await assert.rejects(publisher.observe(observation),/network_failure/);
  await publisher.observe(observation);
  const posts=calls.filter(c=>c.method==='POST');assert.deepEqual(posts[0].body,posts[1].body);
});
test('member pause sends an end event and stops subsequent sharing',async()=>{
  const {publisher,calls}=setup();await publisher.connect();await publisher.observe(observation);
  await publisher.pause();assert.equal(calls.at(-1).body.running,false);
  assert.equal(await publisher.observe(observation),false);
});
