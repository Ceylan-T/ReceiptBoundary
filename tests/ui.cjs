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
assert.match(get('context').textContent,/5 \/ 5 spans linked/);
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
get('shareDialog').showModal = () => {};
click('brief');
assert.match(get('preview').textContent,/incident summary/);
assert.doesNotMatch(get('preview').textContent,/results.csv|sha256:|synthetic-export-agent/);
dom.window.close();
console.log('Replay Studio controls OK');
