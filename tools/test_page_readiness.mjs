import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

// Exercise the production readiness predicate in a minimal DOM model.
// This is not a real HA browser or a full installation test.
const source=readFileSync(new URL('../custom_components/intelbras_mfr/page.js',import.meta.url),'utf8');
const anchor='  const delay=()=>';
assert.equal(source.split(anchor).length,2);
const sandbox={window:{},HTMLElement:class {},customElements:{get(){},define(){}}};
vm.runInNewContext(source.replace(anchor,'  window.readiness=readyTree;\n'+anchor),sandbox);
const ready=sandbox.window.readiness;
const node=(localName,{shell=false,children=[],shadowChildren=[],initial=false,hidden=false}={})=>({
    localName,children,hidden,style:{display:''},_initialReady:initial,
    querySelector(){return null;},
    shadowRoot:{children:shadowChildren,childElementCount:shadowChildren.length,querySelector(){return shell?{}:null;}}
});
test('native tile with an empty internal card is ready once its own shell renders',()=>{
    const child=node('hui-placeholder-card');
    assert.equal(ready(node('hui-tile-card',{shell:true,shadowChildren:[child]}),true),true);
});
test('native button with no shell is not ready',()=>{
    assert.equal(ready(node('hui-button-card'),true),false);
});
test('an unfinished custom card is never considered ready',()=>{
    assert.equal(ready(node('intelbras-mfr-people-card'),true),false);
});
test('a completed hidden summary is ready without a rendered child',()=>{
    assert.equal(ready(node('intelbras-mfr-result-summary-card',{initial:true,hidden:true}),true),true);
});
test('vertical stack still checks nested children',()=>{
    assert.equal(ready(node('hui-vertical-stack-card',{shadowChildren:[node('intelbras-mfr-people-card')]}),true),false);
});
