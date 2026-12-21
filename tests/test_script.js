const fs=require('fs'),dir=process.argv[2];
const core=fs.readFileSync(dir+'/fsrs7_core.js','utf8'),glue=fs.readFileSync(dir+'/fsrs7_glue.js','utf8');
const P=[0.1104,2.2395,3.9221,11.7841,6.1686,0.6457,3.6807,1.9795,0.0,1.3826,0.7024,0.5999,0.8146,0.6398,1.0,1.3207,0.6707,3.8668,0.4416,0.0934,1.8631,0.6162,1.0869,0.1567,0.0801,0.2421,0.9464,0.1433,0.7145,0.0,0.5667,0.3734,0.5333,0.3048];
function run(cur,nexts,cd,extra){
  const FSRS7_CONFIG=Object.assign({enabled:true,params:P,retention:0.9,fuzz:true,maxInterval:36500,decks:[]},extra||{});
  const states={current:{normal:cur},again:{normal:nexts[0]},hard:{normal:nexts[1]},good:{normal:nexts[2]},easy:{normal:nexts[3]}};
  const customData={again:{...cd},hard:{...cd},good:{...cd},easy:{...cd}};
  new Function('FSRS7_CONFIG','states','customData','ctx',core+glue)(FSRS7_CONFIG,states,customData,{deckName:'Default',seed:42});
  return {states,customData};
}
const show=s=>{const n=s.normal;if(n.review)return 'review '+n.review.scheduledDays+'d';
 if(n.learning)return 'learn '+n.learning.scheduledSecs+'s';if(n.relearning)return 'relearn '+n.relearning.learning.scheduledSecs+'s';return JSON.stringify(n)};
const MS={stability:7.5,difficulty:6.1}; // Anki's own (FSRS-6) memory state
const rv=d=>({review:{scheduledDays:d,elapsedDays:0,easeFactor:2.5,lapses:0,leeched:false,memoryState:MS}});
function memOf(n){if(n.review)return n.review.memoryState;if(n.learning)return n.learning.memoryState;if(n.relearning)return n.relearning.review.memoryState;}
const lrn={learning:{remainingSteps:2,scheduledSecs:60,elapsedSecs:0,memoryState:MS}};
const relrn={relearning:{review:{...rv(1).review,lapses:1},learning:{remainingSteps:1,scheduledSecs:600,elapsedSecs:0,memoryState:MS}}};
function keepsMem(r){for(const k of ['again','hard','good','easy']){const m=memOf(r.states[k].normal);if(JSON.stringify(m)!==JSON.stringify(MS))throw new Error('memoryState changed for '+k+': '+JSON.stringify(m));}}
let r=run({new:{position:1}},[lrn,lrn,lrn,rv(4)],{});
keepsMem(r);console.log('new card    :',['again','hard','good','easy'].map(k=>show(r.states[k])).join(' | '));
let cd=r.customData.good;
r=run(lrn,[lrn,lrn,lrn,rv(4)],{...cd,t7:cd.t7-600});
keepsMem(r);console.log('good,+10min :',['again','hard','good','easy'].map(k=>show(r.states[k])).join(' | '));
const t=Math.floor(Date.now()/1000)-10*86400;
r=run(rv(10),[relrn,rv(9),rv(12),rv(20)],{s7:21.5,f7:237,d7:5,t7:t});
keepsMem(r);console.log('review +10d :',['again','hard','good','easy'].map(k=>show(r.states[k])).join(' | '), '| lapses after again:', JSON.stringify(r.states.again.normal).match(/"lapses":\d/)[0]);
r=run(rv(10),[relrn,rv(9),rv(12),rv(20)],{s7:21.5,f7:237,d7:5,t7:t},{fsrsLearningSteps:false});
keepsMem(r);console.log('steps off   :',['again','hard','good','easy'].map(k=>show(r.states[k])).join(' | '));
// filtered deck rescheduling
const fstates={current:{filtered:{rescheduling:{originalState:rv(10)}}}};
['again','hard','good','easy'].forEach((k,i)=>fstates[k]={filtered:{rescheduling:{originalState:[relrn,rv(9),rv(12),rv(20)][i]}}});
const cdf={again:{},hard:{},good:{},easy:{}};
new Function('FSRS7_CONFIG','states','customData','ctx',core+glue)({enabled:true,params:P,retention:0.9,fuzz:false,decks:[]},fstates,cdf,{deckName:'F',seed:1});
console.log('filtered    :',fstates.good.filtered.rescheduling.originalState.review.scheduledDays+'d', JSON.stringify(cdf.good).length+' bytes customData');
console.log('Anki memory state untouched in every case: OK');
// Anki proposes graduating a learning card on Good (last step), FSRS-7 wants < 1 day:
// FSRS-7 must keep it in learning.
{
  const t0 = Math.floor(Date.now() / 1000);
  const fresh = run({new:{position:1}},[lrn,lrn,rv(1),rv(4)],{}).customData.again; // state after Again
  const r = run({learning:{remainingSteps:1,scheduledSecs:60,elapsedSecs:60,memoryState:MS}},
                [lrn, lrn, rv(1), rv(4)], {...fresh, t7: t0 - 60});
  keepsMem(r);
  const g = r.states.good.normal;
  if (!g.learning || g.learning.scheduledSecs < 600) throw new Error('Good was graduated: ' + JSON.stringify(g));
  console.log('learning card, Good a minute after Again: stays in learning for', g.learning.scheduledSecs, 's: OK');
}
