// Run with node tests/opt7_search.cjs from the project root.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const calls=[], pending=[], events={};
const input={value:'',addEventListener:(n,fn)=>events[n]=fn};
const ctx={
  document:{getElementById:()=>input,querySelectorAll:()=>[]},
  URLSearchParams,AbortController,TextEncoder,setTimeout,clearTimeout,
  fetch:(path,options)=>new Promise((resolve,reject)=>{
    calls.push({path,options});pending.push(ok=>ok?resolve({ok:true,json:async()=>({})}):reject(Error('fail')));
  })
};
const run=code=>vm.runInNewContext(code,ctx);
const js=fs.readFileSync('app/static/settlements.js','utf8');
run(js.slice(0,js.indexOf("bind('prepare'"))+js.slice(js.indexOf("bind('generatedSearch'"),js.indexOf("for(const id of ['checkSearch'")));
run("settlement={id:'A'};step=2;renderGenerated=()=>generatedData(inputPath())");
ctx.inputPath=()=>input.value;
const wait=()=>new Promise(r=>setTimeout(r,230));
(async()=>{
  events.compositionstart({});
  input.value='z';events.input({isComposing:true});await wait();
  assert.equal(calls.length,0);
  events.compositionend({});
  for(const c of ['中','中国','中国电']){input.value=c;events.input({})}
  await wait();assert.equal(calls.length,1);
  assert.equal(calls[0].path,'/api中国电');
  const a=run("generatedData('中国电')");assert.equal(calls.length,1);
  pending.shift()(true);await a;await run("generatedData('中国电')");assert.equal(calls.length,1);
  let b=run("generatedData('b')"),c=run("generatedData('c')");
  assert(calls[1].options.signal.aborted);pending.shift()(true);await b;
  pending.shift()(false);await assert.rejects(c);
  const retry=run("generatedData('c')");pending.shift()(true);await retry;
  run("clearCheckCache()");
  const again=run("generatedData('c')");pending.shift()(true);await again;
  assert.equal(calls.length,5);console.log('IME, debounce, pending, cache, cancel, retry, reset OK');
})().catch(e=>{console.error(e);process.exitCode=1});
