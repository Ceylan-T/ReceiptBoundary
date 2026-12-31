// Run with Node + jsdom 26 on the project's own trusted --demo output only.
const assert = require('node:assert/strict');
const {JSDOM} = require('jsdom');
const dom = new JSDOM(require('node:fs').readFileSync(process.argv[2], 'utf8'),
                     {runScripts:'dangerously'});
const d = dom.window.document;
const get = id => d.getElementById(id);
const click = id => get(id).click();
const go = label => [...d.querySelectorAll('button')].find(b=>b.textContent===label).click();
assert.match(get('title').textContent,/3 of 4/);
assert.match(get('context').textContent,/Blocked/);
assert.match(get('context').textContent,/5 \/ 6 spans linked/);
go('Go to tool #10');
assert.match(d.querySelector('.event.selected').textContent,/timeout/);
click('global');
assert.equal(d.querySelectorAll('#view .event').length,17);
click('triage');
assert.match(get('view').textContent,/LATE_EVIDENCE/);
go('Claim #7');
assert.match(get('view').textContent,/No matching effectBy endSupported/);
click('compare');
assert.match(get('view').textContent,/First difference/);
const alignment = dom.window.align([{kind:'intent'},{kind:'claim'}],
  [{kind:'intent'},{kind:'tool_outcome'},{kind:'claim'}]);
assert.equal(alignment.map(x=>x.kind).join(','),'Matched,Added,Matched');
// Bookmarks round-trip and exact bundle protection.
click('timeline');
const eventAtStart=dom.window.eval('selected.events[cursor].seq');
go('Bookmark event');
assert.match(get('notes').textContent,/1.*\*/);
click('notes');
const textarea=d.querySelector('#view textarea');
textarea.value='<img src=x onerror=alert(1)> check locally';
textarea.oninput();
assert.equal(d.querySelector('#view img'),null);
const exported=dom.window.noteData();
assert.equal(exported.bookmarks[0].seq,eventAtStart);
assert.equal(dom.window.validateNotes(exported).get(eventAtStart),textarea.value);
const wrong=JSON.parse(JSON.stringify(exported));wrong.inputs.current.agent='bad';
assert.throws(()=>dom.window.validateNotes(wrong),/another input bundle/);
const duplicate=JSON.parse(JSON.stringify(exported));duplicate.bookmarks.push(duplicate.bookmarks[0]);
assert.throws(()=>dom.window.validateNotes(duplicate),/duplicate bookmark/);
const stale=JSON.parse(JSON.stringify(exported));stale.bookmarks[0].seq=9999;
assert.throws(()=>dom.window.validateNotes(stale),/does not reference an event/);
dom.window.confirm=()=>false;
assert.equal(dom.window.eval('init(bundle)'),false);
assert.equal(dom.window.noteData().bookmarks.length,1);
go('Jump to #'+eventAtStart);
assert.equal(dom.window.eval('selected.events[cursor].seq'),eventAtStart);
d.body.dispatchEvent(new dom.window.KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));
assert.equal(dom.window.eval('selected.events[cursor].seq'),eventAtStart-1);
dom.window.confirm=()=>true;
assert.equal(dom.window.eval('init(bundle)'),true);
assert.equal(dom.window.noteData().bookmarks.length,0);
get('shareDialog').showModal = () => {};
click('brief');
assert.match(get('preview').textContent,/incident summary/);
assert.doesNotMatch(get('preview').textContent,/results.csv|sha256:|synthetic-export-agent/);
dom.window.close();
console.log('Replay Studio controls OK');

// Check both file-picker modes without sending requests.
const local = new JSDOM(require('node:fs').readFileSync(process.argv[2],'utf8'),
  {runScripts:'dangerously',url:'http://127.0.0.1:12345/?token=demo'});
const doc=local.window.document;
const mode=doc.getElementById('sourceMode');
function enabledNames(){
  return [...doc.querySelectorAll('#load input:not(:disabled)')].map(e=>e.name);
}
assert.ok(!enabledNames().includes('case'));
mode.value='case';mode.onchange();
assert.deepEqual(enabledNames(),['case']);
mode.value='exports';mode.onchange();
assert.ok(enabledNames().includes('agent'));
assert.match(doc.getElementById('context').textContent,/Call tree/);
assert.match(doc.getElementById('context').textContent,/Uncovered 400 ns/);
local.window.close();
