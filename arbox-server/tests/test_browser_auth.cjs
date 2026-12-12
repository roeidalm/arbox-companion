const test=require('node:test'),assert=require('node:assert/strict');
const auth=require('../frontend/browser-auth.js');

test('expired Cloudflare HTML, redirects and non-JSON errors trigger a top-level login recovery',async()=>{
  for(const response of [new Response('<html>login</html>',{headers:{'content-type':'text/html'}}),
    new Response('',{status:401}),new Response('{"error":"Unauthorized"}',{status:401,headers:{'content-type':'application/json'}}),{type:'opaqueredirect',status:0}])
    await assert.rejects(auth.json(response),e=>e.authRequired===true);
  const result=await auth.json(new Response('{"configured":true}',{headers:{'content-type':'application/json'}}));
  assert.equal(result.configured,true);
});
test('cookie restoration works with empty storage while view-only keys cannot manufacture authorization',async()=>{
  const calls=[];
  assert.equal(await auth.restore(async(...args)=>{calls.push(args);return {authenticated:true};},null,{getItem:()=>null}),true);
  assert.deepEqual(calls,[['/api/browser-session',{method:'POST',body:'{}'}]]);
  assert.equal(await auth.restore(async()=>{const e=Error('read only');e.status=401;throw e;},null,{getItem:()=> 'view-only'}),false);
});
test('temporary network and Cloudflare failures retain recovery rather than pretending the credential disappeared',async()=>{
  const error=Error('offline');
  await assert.rejects(auth.restore(async()=>{throw error;},'existing',null),e=>e===error);
  assert.equal(auth.returnPath({pathname:'/mine',search:'?history=1'}),'/mine?history=1');
  assert.equal(auth.returnPath({pathname:'/api/health'}),'/schedule');
  assert.equal(auth.returnPath({pathname:'//attacker.example'}),'/schedule');
});

test('blocked browser storage getters still allow restoration with the secure cookie', async () => {
  const auth=require('../frontend/browser-auth.js');let calls=0;
  assert.equal(await auth.restore(async(path,options)=>{
    calls++;assert.equal(path,'/api/browser-session');assert.equal(options.headers,undefined);
    return {authenticated:true};
  },null,()=>{throw Error('SecurityError: Storage disabled');}),true);
  assert.equal(calls,1);
});
