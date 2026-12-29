// Exercise the shipped local player and report data with no browser, filesystem scripts or network.
'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const template=fs.readFileSync(require('node:path').join(__dirname,'../jingxu/scripts/jx/quality_page.html'),'utf8');
const generated=fs.readFileSync(process.argv[2],'utf8');
const json=generated.split('<script id="jx-data" type="application/json">')[1].split('</script>')[0];
const doc=JSON.parse(json),report=doc.report;
class Element{
 constructor(tag='div'){
   this.tagName=tag.toUpperCase();this.textContent='';this.children=[];this.value=0;this.readyState=4;
   this.currentTime=0;this.paused=true;this.style={};this.attributes={};this.classList={toggle(){}};
 }
 append(...nodes){this.children.push(...nodes)}
 replaceChildren(...nodes){this.children=nodes}
 setAttribute(k,v){this.attributes[k]=v}
 pause(){this.paused=true}
 play(){this.paused=false;return Promise.resolve()}
}
const map=new Map(),listeners={};
function get(id){if(!map.has(id))map.set(id,new Element());return map.get(id)}
for(const m of template.matchAll(/<([a-z]+)[^>]*\bid="([^"]+)"/g))map.set(m[2],new Element(m[1]));
get('jx-data').textContent=json;
const document={
 getElementById(id){assert(map.has(id),id+' element missing');return map.get(id)},
 createElement(tag){return new Element(tag)},addEventListener(event,listener){listeners[event]=listener}
};
const context={document,requestAnimationFrame(){return 1},cancelAnimationFrame(){},URL:{}};
const script=template.split('<script>').at(-1).split('</script>')[0];
vm.runInNewContext(script,context,{timeout:2500});
assert.equal(get('title').textContent,report.title);
assert.equal(get('list').children.length,report.cuts.length);
assert.equal(get('position').textContent,'00:00:00');
assert.equal(get('ticks').children.length,report.cuts.length);
assert.equal(doc.now.length,2*report.cuts.length);
get('list').children[0].onclick();
assert.equal(get('video').paused,false);
assert.equal(get('position').textContent,'00:03:18');
get('play').onclick();
assert.equal(get('video').paused,true);
get('both').onclick();
assert.equal(get('oldPane').hidden,false);
assert.equal(get('pane').hidden,false);
assert.equal(get('old').muted,true);
get('seek').oninput({target:{value:120}});
assert.equal(get('position').textContent,'00:05:00');
assert.equal(get('old').currentTime,get('video').currentTime);
listeners.keydown({code:'ArrowLeft',target:{tagName:'BODY'},preventDefault(){}});
assert.equal(get('position').textContent,'00:04:23');
get('next').onclick();assert.equal(get('position').textContent,'00:05:00');
get('sub').onclick();assert.equal(get('caption').textContent,'');
get('oldOnly').onclick();
assert.equal(get('pane').hidden,true);assert.equal(get('old').muted,false);assert.equal(get('video').muted,true);
get('newOnly').onclick();
get('alerts').onclick();assert.equal(get('list').children.length,report.alerts.length);
get('list').children[0].onclick();assert.equal(get('video').paused,false);
get('cuts').onclick();assert.equal(get('video').paused,true);
get('list').children[0].onclick();
get('video').currentTime=6.45;
vm.runInNewContext("draw()",context,{timeout:1000});
assert.equal(get('position').textContent,'00:03:18');
get('loop').onclick();
get('video').currentTime=6.5;
vm.runInNewContext("draw()",context,{timeout:1000});
assert.equal(get('position').textContent,'00:06:12');
get('play').onclick();
console.log('Local review controls and paired thumbnails verified.');
