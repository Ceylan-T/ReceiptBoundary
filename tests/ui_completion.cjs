// Use Node and jsdom 26 against trusted synthetic completion HTML.
const fs=require('node:fs'),assert=require('node:assert/strict'),{JSDOM}=require('jsdom');
const html=fs.readFileSync(process.argv[2],'utf8'),dom=new JSDOM(html,{runScripts:'dangerously'});
const d=dom.window.document,$=id=>d.getElementById(id),view=()=>$('detail').textContent;
assert.match($('status').textContent,/Completion contract not met/);
assert.equal($('entries').children.length,2);
$('statusFilter').value='not_met';$('statusFilter').onchange();
assert.equal($('entries').children.length,1);assert.match(view(),/summary.txt/);
assert.match(view(),/MISSING_INTENT/);assert.match(view(),/REQUIRED_CLAIM_MISSING/);
assert.match(view(),/No recorded evidence references/);
$('reset').click();$('statusFilter').value='met';$('statusFilter').onchange();
assert.equal($('entries').children.length,1);assert.match(view(),/result.csv/);
assert.match(view(),/Collector seq/);
$('reset').click();$('code').value='MISSING_INTENT';$('code').onchange();
assert.equal($('entries').children.length,1);
$('expected').value='no';$('expected').onchange();assert.equal($('entries').children.length,0);
dom.window.close();
// Read-only and escape-safe even if a recorded identity contains markup.
const r=JSON.parse(html.match(/<script id="data" type="application\/json">(.*?)<\/script>/)[1]);
r.entries[0].identity.output_id='</script><img src=x onerror=alert(1)>';
const hostile=html.replace(/(<script id="data" type="application\/json">).*?(<\/script>)/,(_,a,b)=>a+JSON.stringify(r).replaceAll('<','\\u003c')+b);
const safe=new JSDOM(hostile,{runScripts:'dangerously'});assert.equal(safe.window.document.querySelectorAll('img').length,0);
assert.match(safe.window.document.getElementById('entries').textContent,/img src=x/);safe.window.close();
console.log('Completion checklist UI OK');
