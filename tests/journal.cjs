// Run with jsdom against a trusted --demo HTML. Stub only the fetch boundary.
const fs=require('node:fs'),assert=require('node:assert/strict'),{JSDOM}=require('jsdom');
const input=fs.readFileSync(process.argv[2],'utf8');
const initial=JSON.parse(input.match(/<script id="data" type="application\/json">(.*?)<\/script>/)[1]);
initial.journal={snapshot:false};
const page=input.replace(/(<script id="data" type="application\/json">).*?(<\/script>)/,(_,prefix,suffix)=>
  prefix+JSON.stringify(initial).replaceAll('<','\\u003c')+suffix);
let calls=0,response;
const dom=new JSDOM(page,{runScripts:'dangerously',url:'http://127.0.0.1:1234/?token=test',
  beforeParse(window){
    window.fetch=async (url,options)=>{
      assert.equal(url,'http://127.0.0.1:1234/?token=test');
      assert.deepEqual(JSON.parse(options.body),{journal_refresh:true});
      calls++;
      return {ok:!response.error,json:async()=>response};
    };
  }});
const w=dom.window,d=w.document,$=id=>d.getElementById(id),view=()=>$('journalStatus').textContent;
(async()=>{
  assert.equal(calls,0);
  assert.match(view(),/Synthetic demo/);
  assert.equal($('journalRefresh').hidden,false);
  response=JSON.parse(JSON.stringify(initial));
  response.baseline=null;response.gate=null;
  response.journal={snapshot:true,end_seq:17,events:17};
  await $('journalRefresh').onclick();
  assert.equal(calls,1);
  assert.match(view(),/Journal snapshot · collector sequence #17/);
  const original=w.eval('bundle');
  w.eval('toggleNote(selected.events[cursor].seq)');
  w.confirm=()=>{throw Error('unchanged refresh should not confirm')};
  await $('journalRefresh').onclick();
  assert.match(view(),/No new recorded events/);
  assert.equal(w.eval('bundle'),original);
  assert.equal(w.noteData().bookmarks.length,1);
  response=JSON.parse(JSON.stringify(response));
  response.current.report.input_sha256.agent='changed';
  response.journal.end_seq=18;
  w.confirm=()=>false;
  await $('journalRefresh').onclick();
  assert.match(view(),/Refresh cancelled/);
  assert.equal(w.eval('bundle'),original);
  assert.equal(w.noteData().bookmarks.length,1);
  response={error:'Journal replaced'};
  await $('journalRefresh').onclick();
  assert.match(view(),/Refresh failed: Journal replaced/);
  assert.equal(w.eval('bundle'),original);
  dom.window.close();console.log('Journal refresh controls OK');
})().catch(error=>{console.error(error);dom.window.close();process.exitCode=1});
