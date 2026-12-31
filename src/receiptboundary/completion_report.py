"""Standalone, offline view of expected outputs versus recorded completion evidence."""
import json


def render_html(report):
    data = json.dumps(report, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    data = data.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return TEMPLATE.replace("__REPORT__", data)


TEMPLATE = r"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>ReceiptBoundary · Completion review</title>
<style>
*{box-sizing:border-box}:root{--ink:#172b41;--quiet:#546882;--line:#dbe3ed;--accent:#12695f;--warn:#9b451d}
body{margin:0;background:#f0f4f7;color:var(--ink);font:15px/1.5 system-ui,sans-serif}header{background:#132c41;color:#fff;padding:18px 4%;font-weight:700}header span{font:12px monospace;color:#a5e2d3;margin-left:12px}main{max-width:1450px;margin:auto;padding:23px 4%}h1,h2,h3,p{margin:0 0 10px}h1{font-size:clamp(25px,4vw,36px);letter-spacing:-1px}h2{font-size:18px}h3{font-size:14px}
.panel{background:#fff;border:1px solid var(--line);border-radius:11px;padding:17px;min-width:0;margin:12px 0;overflow-wrap:anywhere}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:9px;margin:10px 0}.card{background:#f5f8fb;border:1px solid var(--line);border-radius:8px;padding:12px;overflow-wrap:anywhere}.card b{display:block;font-size:22px;color:var(--accent)}.muted{font-size:13px;color:var(--quiet)}.row{display:flex;gap:9px;align-items:center;flex-wrap:wrap}.tag{display:inline-block;padding:3px 8px;font-size:12px;font-weight:650;background:#dff3ee;color:var(--accent);border-radius:5px}.warn{background:#ffecdf;color:var(--warn)}.neutral{background:#e9eef3;color:var(--quiet)}.grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(275px,1fr);gap:13px;align-items:start}
button,select,input{font:inherit;padding:7px 10px;color:inherit;background:white;border:1px solid #bacad7;border-radius:6px;max-width:100%}button{font-weight:600;cursor:pointer}button:disabled{opacity:.45;cursor:default}button:hover{border-color:var(--accent)}label{display:block;color:var(--quiet);font-size:12px}label input,label select{display:block;width:100%;margin:3px 0 8px}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:left}td,th{padding:9px 6px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}th{background:#f1f5f8;color:var(--quiet)}td button{background:none;border:0;padding:3px;text-align:left;overflow-wrap:anywhere;color:#155f68}.selected{background:#ecf8f3}
pre{font:12px/1.6 monospace;white-space:pre-wrap;overflow-wrap:anywhere;padding:11px;border-radius:7px;background:#edf3f8;max-height:350px;overflow:auto}dl{margin:0}dt{font-size:12px;color:var(--quiet);margin:8px 0 2px}dd{margin:0;overflow-wrap:anywhere}.finding{border-left:3px solid #d27a49;padding-left:11px;margin:12px 0}.finding strong{display:block;margin-bottom:3px}hr{border:0;border-bottom:1px solid var(--line);margin:16px 0}
[hidden]{display:none!important}@media(max-width:850px){.grid{grid-template-columns:1fr}}
</style>
<header>◈ ReceiptBoundary <span>COMPLETION CONTRACT / OFFLINE</span></header>
<main><h1>Expected outputs checklist</h1><p>Review each declared output against recorded intents, claims, effect receipts and applicable artifact evidence.</p><p class="muted">A met checklist item means the supplied records satisfy its explicit contract. No external effects are verified beyond the supplied evidence, and a missing receipt does not prove a retry is safe.</p>
<section class="panel"><div id="status" class="row"></div><div id="cards" class="cards"></div><div id="hashes"></div></section>
<div class="grid"><section class="panel"><h2>Output entries</h2><div class="row">
<label>Status<select id="statusFilter"><option value="">All entries</option><option value="met">Met</option><option value="not_met">Not met</option><option value="unexpected_allowed">Unexpected allowed</option></select></label>
<label>Contract scope<select id="expected"><option value="">Expected and unexpected</option><option value="yes">Expected only</option><option value="no">Unexpected only</option></select></label>
<label>Finding code<select id="code"><option value="">All codes</option></select></label>
<label>Find run, operation or output<input id="query" type="search"></label><button id="reset">Clear filters</button>
</div>
<div class="row"><button id="prev">Previous</button><span class="muted" id="count"></span><button id="next">Next</button></div>
<div class="scroll"><table><thead><tr><th>Output identity</th><th>Status</th><th>Expected</th><th>Claims</th><th>Codes</th></tr></thead><tbody id="entries"></tbody></table></div>
<p id="empty" hidden class="muted">No matching entries.</p></section><aside class="panel" id="detail" aria-label="Selected completion evidence"></aside></div>
<details class="panel"><summary>Full completion report JSON (sensitive identifiers and evidence)</summary><pre id="raw"></pre></details>
<p class="muted">No tools or requests run from this page; nothing is changed or retried. Review identifiers and digests before sharing.</p></main>
<script id="data" type="application/json">__REPORT__</script>
<script>
'use strict';
const $=id=>document.getElementById(id),r=JSON.parse($('data').textContent);
function add(p,t,v='',c=''){const el=document.createElement(t);el.className=c;el.textContent=v;p.append(el);return el}
const box=(p,c='')=>add(p,'div','',c);
const pretty=x=>String(x).replaceAll('_',' ');
const badge=(p,status)=>add(p,'span',pretty(status),'tag '+(status==='not_met'?'warn':status==='unexpected_allowed'?'neutral':''));
const exact=x=>x==null?'Not applicable':String(x);
function field(p,label,value){add(p,'dt',label);add(p,'dd',exact(value))}
const descriptions={
 MISSING_INTENT:'No matching intent was recorded for the expected identity.',
 ORPHAN_RECEIPT:'Receipt evidence was recorded without a matching intent.',
 DIGEST_MISMATCH:'The declared digest and recorded intent do not agree.',
 REQUIRED_CLAIM_MISSING:'The output contract requires a claim that is not recorded.',
 LATE_EVIDENCE:'Matching evidence was not available at a recorded claim boundary.',
 CLAIM_UNSUPPORTED:'A recorded claim is not supported by its applicable evidence.',
 END_UNSUPPORTED:'Completion is not supported at the end of the supplied evidence.',
 ARTIFACT_UNVERIFIED:'Applicable artifact evidence did not satisfy the verification requirement.',
 UNEXPECTED_IDENTITY:'An observed output is not declared by the contract.'
};
add($('status'),'span',r.complete?'Completion contract met':'Completion contract not met','tag '+(r.complete?'':'warn'));
add($('status'),'span',r.entries.length+' entries','muted');
for(const status of ['met','not_met','unexpected_allowed']){
 const b=add($('cards'),'button','','card');b.style.textAlign='left';badge(b,status);add(b,'b',exact(r.counts[status]));
 b.onclick=()=>{$('statusFilter').value=$('statusFilter').value===status?'':status;page=0;render()};
}
if(r.contract_sha256||r.input_sha256){
 const d=add($('hashes'),'details');add(d,'summary','Contract and input SHA-256 fingerprints');add(d,'pre',JSON.stringify({contract_sha256:r.contract_sha256,input_sha256:r.input_sha256},null,2));
}
for(const code of [...new Set(r.entries.flatMap(e=>e.codes))].sort())add($('code'),'option',code).value=code;
let page=0,selected=null;
function detail(){
 const p=$('detail');p.replaceChildren();add(p,'h2','Completion evidence');
 if(!selected){add(p,'p','Select a matching output to investigate.','muted');return}
 const x=selected;badge(p,x.status);
 const dl=add(p,'dl');
 for(const [k,v] of Object.entries(x.identity))field(dl,pretty(k),v);
 field(dl,'Expected by contract',x.expected?'Yes':'No');
 field(dl,'Claim required',x.required_claim==null?'Not applicable':x.required_claim?'Yes':'No');
 field(dl,'Claims recorded',x.claim_count);field(dl,'Expected digest',x.expected_digest);field(dl,'Recorded intent digest',x.intent_digest);
 add(p,'hr');add(p,'h3','Finding details');
 if(!x.codes.length)add(p,'p','No finding codes recorded for this entry.','muted');
 for(const code of x.codes){const div=box(p,'finding');add(div,'strong',code);add(div,'p',descriptions[code]||'See supplied completion report.')}
 add(p,'h3','Recorded evidence references');
 if(x.evidence.length){
   const table=add(p,'table'),head=add(add(table,'thead'),'tr');
   for(const label of ['Source','Line','Collector seq'])add(head,'th',label);
   for(const e of x.evidence){const tr=add(table,'tr');for(const value of [e.source,e.line,e.seq])add(tr,'td',exact(value))}
 }else add(p,'p','No recorded evidence references for this entry.','muted');
 if(x.evidence_omitted)add(p,'p',x.evidence_omitted+' additional references omitted.','muted');
 add(p,'p','References identify supplied records. They are not a guarantee of physical execution.','muted');
}
function render(){
 const status=$('statusFilter').value,expected=$('expected').value,code=$('code').value,q=$('query').value.toLowerCase();
 const list=r.entries.filter(e=>(!status||e.status===status)&&(!expected||e.expected===(expected==='yes'))&&(!code||e.codes.includes(code))&&(!q||Object.values(e.identity).some(v=>String(v).toLowerCase().includes(q))));
 const size=30,max=Math.max(0,Math.ceil(list.length/size)-1);page=Math.min(page,max);
 $('count').textContent=list.length?(page*size+1)+'–'+Math.min((page+1)*size,list.length)+' / '+list.length+' entries':'0 matching entries';
 $('prev').disabled=page===0;$('next').disabled=page===max;
 const visible=list.slice(page*size,(page+1)*size);if(!visible.includes(selected))selected=visible[0]||null;
 const tbody=$('entries');tbody.replaceChildren();$('empty').hidden=!!visible.length;
 for(const e of visible){
   const row=add(tbody,'tr','',e===selected?'selected':'');
   const b=add(add(row,'td'),'button',Object.values(e.identity).join(' / '));
   b.onclick=()=>{selected=e;for(const x of tbody.children)x.classList.toggle('selected',x===row);detail()};
   badge(add(row,'td'),e.status);add(row,'td',e.expected?'Yes':'No');add(row,'td',exact(e.claim_count));
   add(row,'td',e.codes.join(' · ')||'—');
 }
 detail();
}
$('statusFilter').onchange=$('expected').onchange=$('code').onchange=$('query').oninput=()=>{page=0;render()};
$('reset').onclick=()=>{for(const id of ['statusFilter','expected','code','query'])$(id).value='';page=0;render()};
$('prev').onclick=()=>{page--;render()};$('next').onclick=()=>{page++;render()};
$('raw').textContent=JSON.stringify(r,null,2);
render();
</script></html>"""
