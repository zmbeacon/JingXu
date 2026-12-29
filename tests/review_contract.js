// Pure offline test of the bundled script using a minimal in-memory document.
// Does not open a browser or a network socket. Use the trusted local template only.
'use strict';
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const template=fs.readFileSync(require('node:path').join(__dirname,'../jingxu/scripts/jx/review_page.html'),'utf8');
const record=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
const elms=new Map();
class MockNode {
 constructor(){
  this.value='';this.children=[];this.attrs={};this.style={};this.listeners={};this.currentTime=0;
  this.paused=true;this.ended=false;this.open=false;this.hidden=false;this.textContent='';
  this.classList={toggle(){},add(){},remove(){}};
 }
 appendChild(x){this.children.push(x)}
 setAttribute(k,v){this.attrs[k]=v}
 removeAttribute(k){delete this.attrs[k]}
 toggleAttribute(k,v){this.attrs[k]=v}
 getBoundingClientRect(){return {left:0,right:50}}
 addEventListener(k,h){this.listeners[k]=h}
 showModal(){this.open=true}
 close(){this.open=false}
 focus(){}
 select(){}
 pause(){this.paused=true}
}
function get(id){if(!elms.has(id))elms.set(id,new MockNode());return elms.get(id)}
get('data').textContent=JSON.stringify(record);
let blob;
const document={getElementById:get,createElement:()=>new MockNode(),addEventListener:()=>{}};
const context={document,URL:{createObjectURL(b){blob=b;return 'blob:local'},revokeObjectURL(){}},
   localStorage:{getItem:()=>null,setItem:()=>{}},Blob,atob,
   requestAnimationFrame(){},cancelAnimationFrame(){},window:{}};
const script=template.split('<script>').at(-1).split('</script>')[0];
vm.runInNewContext(script,context,{timeout:3000});
assert.equal(get('strip').children.length,record.shots.length);
get('approve').onclick();
if(record.readyCount>1){
 get('next').onclick();
 assert.equal(get('shotTitle').textContent,record.shots[1].id);
 get('retry').onclick();
 get('note').oninput({target:{value:'重拍意见 <script>仅作为数据</script>'}});
}
get('export').onclick();
assert.equal(get('exportBox').open,true);
assert.equal(get('saveReview').download.endsWith('.json'),true);
(async()=>{
 const s=await blob.text();
 assert.equal(s,get('exportText').value);
 const parsed=JSON.parse(s);
 assert.equal(parsed.decisions.length,record.readyCount);
 assert.equal(parsed.decisions[0].verdict,'pass');
 if(record.readyCount>1)assert.equal(parsed.decisions[1].verdict,'retake');
 get('hideExport').onclick();
 assert.equal(get('exportBox').open,false);
 fs.writeFileSync(process.argv[3],s,{encoding:'utf8'});
 console.log('Review export serialization and copy fallback agree.');
})().catch(e=>{console.error(e);process.exitCode=1});
