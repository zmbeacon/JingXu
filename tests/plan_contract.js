// Compare the arithmetic of the shipped plan board with independent CLI output.
'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(require('node:path').join(__dirname,'../jingxu/scripts/jx/plan_page.html'),'utf8');
const compute=html.split('/* START_FORECAST */')[1].split('/* END_FORECAST */')[0];
const input=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
const ctx={};vm.runInNewContext(compute,ctx,{timeout:3000});
const approx=(a,b)=>assert(Math.abs(a-b)<.00051,'Mismatch '+a+' '+b);
for(const group of input){
 for(const expected of group.expected){
   const a=expected.assumptions;
   const plan=ctx.forecastForPage(group.data,{rate:a.rate,speed:a.fallback_sec_per_ten,minutes:a.minutes,
     setup:a.setup_minutes_per_batch,cap:a.max_cu,attempts:a.attempts,limit:a.limit,profiles:a.profiles});
   assert.equal(plan.status,expected.status);
   if(plan.status==='insufficient_scenario'){
     assert.equal(plan.minTime,expected.minimum_minutes);assert.equal(plan.minCU,expected.minimum_cu);
     assert.equal(plan.blocked,expected.blocked[0]);continue;
   }
   approx(plan.units,expected.estimate_cu);approx(plan.hours,expected.estimate_hours);
   approx(plan.withReserve,expected.cu_including_reserve);
   assert.equal(plan.rows.length,expected.batch_count);
   plan.rows.forEach((row,i)=>{
     const b=expected.batches[i];
     assert.equal(row.start,b.start);assert.equal(row.end,b.end);assert.equal(row.count,b.count);
     approx(row.minutes,b.minutes_including_setup);approx(row.cu,b.cu);
   });
 }
}
console.log('Budget totals, whole-shot boundaries and minimums match across all scenarios.');
