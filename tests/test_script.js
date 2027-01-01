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
// a review card answered `e` days ago (default: on time, e = d)
const rv=(d,e)=>({review:{scheduledDays:d,elapsedDays:e===undefined?d:e,easeFactor:2.5,lapses:0,leeched:false,memoryState:MS}});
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
// Anki's reviewer passes ctx.seed as a BigInt (protobuf-es uint64): must not throw.
{
  const t = Math.floor(Date.now()/1000) - 10*86400;
  const FSRS7_CONFIG = {enabled:true,params:P,retention:0.9,fuzz:true,maxInterval:36500,decks:[]};
  const states = {current:{normal:rv(10)},again:{normal:relrn},hard:{normal:rv(9)},good:{normal:rv(12)},easy:{normal:rv(20)}};
  const cd = {s7:21.5,f7:237,d7:5,t7:t};
  const customData = {again:{...cd},hard:{...cd},good:{...cd},easy:{...cd}};
  const errors = []; const origErr = console.error; console.error = (...a) => errors.push(a.join(' '));
  new Function('FSRS7_CONFIG','states','customData','ctx',core+glue)(FSRS7_CONFIG,states,customData,{deckName:'Default',seed:BigInt('12345678901234567890')});
  console.error = origErr;
  if (errors.length) throw new Error('script failed with a BigInt seed: ' + errors[0]);
  if (states.good.normal.review.scheduledDays === 12) throw new Error('FSRS-7 interval not applied');
  console.log('BigInt seed (as in Anki\'s reviewer): good ->', states.good.normal.review.scheduledDays, 'days: OK');
}
// All or nothing: an internal error leaves Anki's states and customData untouched.
{
  const FSRS7_CONFIG = {enabled:true,params:null,retention:0.9,fuzz:true,decks:[]}; // broken params
  const mk = () => ({current:{normal:rv(10)},again:{normal:relrn},hard:{normal:rv(9)},good:{normal:rv(12)},easy:{normal:rv(20)}});
  const states = mk(), before = JSON.stringify(states);
  const customData = {again:{x:1},hard:{x:1},good:{x:1},easy:{x:1}}, cdBefore = JSON.stringify(customData);
  const origErr = console.error; console.error = () => {};
  new Function('FSRS7_CONFIG','states','customData','ctx',core+glue)(FSRS7_CONFIG,states,customData,{deckName:'D',seed:1n});
  console.error = origErr;
  if (JSON.stringify(states) !== before || JSON.stringify(customData) !== cdBefore) throw new Error('partial changes left after an error');
  console.log('internal error -> Anki\'s own states and customData kept exactly: OK');
}
// customData never goes over Anki's 100-byte limit, whatever else is stored there.
{
  const t = Math.floor(Date.now()/1000) - 86400;
  for (const extra of [{}, {v:'reschedule'}, {v:'reschedule', note:'éééééééééé'}, {big:'x'.repeat(70)}]) {
    const cd0 = {s7:0.00012346, f7:0.00012346, d7:1.2346, t7:t, ...extra};
    const r = run(rv(10), [relrn, rv(9), rv(12), rv(20)], cd0);
    for (const k of ['again','hard','good','easy']) {
      const str = JSON.stringify(r.customData[k]);
      const bytes = Buffer.byteLength(str, 'utf8');
      if (bytes > 100) throw new Error('customData ' + bytes + ' bytes: ' + str);
      for (const key in extra) if (r.customData[k][key] !== extra[key]) throw new Error('other key lost: ' + key);
    }
    console.log('customData with', JSON.stringify(extra), '->', Buffer.byteLength(JSON.stringify(r.customData.good)), 'bytes, FSRS-7 state', r.customData.good.s7 === undefined ? 'left out' : 'kept');
  }
}
// A stored state older than the card's last answer (answered where the script
// didn't run, e.g. while paused) must not be used: Anki's memory state has seen
// that answer, the stored state hasn't.
{
  const now = Math.floor(Date.now()/1000);
  const nexts = [relrn, rv(9), rv(12), rv(20)];
  const old = {s7:21.5, f7:237, d7:5, t7:now - 30*86400};          // FSRS-7 last saw an answer 30 days ago
  const stale = run(rv(10, 10), nexts, old);                         // Anki: last answered 10 days ago
  const boot = run(rv(10, 10), nexts, {});                           // a card without FSRS-7 state
  const fine = run(rv(30, 30), nexts, old);                          // Anki agrees: answered 30 days ago
  const near = run(rv(29, 29), nexts, old);                          // day boundaries: still the same answer
  const pick = r => JSON.stringify([r.states, r.customData.good.s7, r.customData.good.d7]);
  if (pick(stale) !== pick(boot)) throw new Error('stale state used: ' + pick(stale) + ' vs ' + pick(boot));
  if (pick(fine) === pick(run(rv(30, 30), nexts, {}))) throw new Error('valid state ignored');
  if (near.customData.good.s7 === run(rv(29, 29), nexts, {}).customData.good.s7) throw new Error('valid state ignored near a day boundary');
  keepsMem(stale);
  console.log('stored state older than the last answer -> Anki\'s memory state used instead: OK');
}
// A learning card that got a date by hand ("Set due date"): Anki gives it interval 0 and
// counts the days from there. Its state isn't outdated.
{
  const now = Math.floor(Date.now()/1000), nexts = [relrn, rv(9), rv(12), rv(20)], own = {s7:0.6, f7:0.5, d7:5.2, t7:now - 14*86400};
  const pick = r => JSON.stringify([r.states.good.normal.review.scheduledDays, r.states.easy.normal.review.scheduledDays, r.customData.good.s7]);
  for (const late of [0, 3]) {
    const by_hand = run(rv(0, late), nexts, own), right = run(rv(14, 14), nexts, own);
    if (pick(by_hand) !== pick(right)) throw new Error('date by hand on a learning card: ' + pick(by_hand) + ' instead of ' + pick(right));
  }
  console.log('learning card with a date set by hand keeps its state: OK');
}
// In a filtered deck Anki keeps the cards that come back today and sends the others home. It tells
// them apart by the wrapping, which has to follow FSRS-7's interval.
{
  const wrap = n => ({filtered:{rescheduling:{originalState:n}}});
  for (const [steps, cur, cd] of [['new', {new:{position:1}}, {}], ['learning', {learning:{...lrn.learning, elapsedSecs:3600}}, {s7:0.6, f7:0.5, d7:5, t7:Math.floor(Date.now()/1000) - 3600}],
                                  ['review', rv(10), {s7:21.5, f7:237, d7:5, t7:Math.floor(Date.now()/1000) - 10*86400}]]) {
    const states = {current:wrap(cur), again:wrap(steps === 'review' ? relrn : lrn), hard:steps === 'review' ? {normal:rv(9)} : wrap(lrn), good:{normal:rv(12)}, easy:{normal:rv(20)}};
    const customData = {again:{...cd},hard:{...cd},good:{...cd},easy:{...cd}};
    new Function('FSRS7_CONFIG','states','customData','ctx',core+glue)({enabled:true,params:P,retention:0.9,fuzz:false,maxInterval:36500,decks:[]},states,customData,{deckName:'Default',seed:42});
    const home = ['again','hard','good','easy'].map(k => {
      const n = states[k].normal || states[k].filtered.rescheduling.originalState;
      if (!states[k].normal !== !n.review) throw new Error(steps + ', ' + k + ': ' + JSON.stringify(states[k]));
      return !!states[k].normal;
    });
    if (home[0] || !home[3]) throw new Error('the test needs both kinds: ' + steps + ' ' + home);
  }
  console.log('filtered deck: only cards that come back today stay in it: OK');
}
// The same in (re)learning, where a missed lapse would even be ignored: Anki tells
// the time since the last answer in seconds.
{
  const now = Math.floor(Date.now()/1000), nexts = () => JSON.parse(JSON.stringify([relrn, relrn, rv(1), rv(4)])), stepsOf = secs => ({remainingSteps:1, scheduledSecs:600, elapsedSecs:secs, memoryState:MS});
  const relearn = secs => ({relearning:{review:{...rv(1).review, lapses:1}, learning:stepsOf(secs)}}), learn = secs => ({learning:stepsOf(secs)});
  const pick = r => JSON.stringify([r.states.again, r.states.hard, r.states.good, r.states.easy, r.customData.good.s7, r.customData.good.d7]);
  const aged = days => ({s7:10, f7:8, d7:5, t7:now - Math.round(days*86400)});
  for (const [name, cur] of [['relearning', relearn], ['learning', learn]]) {
    for (const [secs, days, valid] of [[600, 30, false], [0, 3, false], [5*86400, 30, false], [2**32 - 300, 30, false],  // answered elsewhere since
                                       [600, 0.007, true], [600, 0.99, true], [86400, 1.9, true], [5*86400, 5.9, true], [2**32 - 300, 0.01, true]]) {
      const used = pick(run(cur(secs), nexts(), aged(days))) !== pick(run(cur(secs), nexts(), {}));
      if (used !== valid) throw new Error(`${name}, Anki says ${secs} s, state ${days} days old: ${used ? 'outdated state used' : 'valid state ignored'}`);
    }
    // 5 minutes below zero in Anki's unsigned number is not 136 years
    if (pick(run(cur(2**32 - 300), nexts(), {})) !== pick(run(cur(0), nexts(), {}))) throw new Error(name + ': shown early -> 136 years');
  }
  const good = run(relearn(600), nexts(), aged(30)).states.good.normal.review.scheduledDays;
  if (good > 20) throw new Error('lapse ignored: Good ' + good + ' days');
  console.log('the same for learning and relearning cards, also when shown early: OK');
}
// A stored state that isn't made of positive numbers (another tool wrote those
// keys) is ignored like a missing one, instead of making every interval NaN.
{
  const nexts = [relrn, rv(9), rv(12), rv(20)];
  const t = Math.floor(Date.now()/1000) - 10*86400;
  const boot = run(rv(10), nexts, {});
  for (const bad of [{s7:'x',f7:237,d7:5,t7:t}, {s7:null,f7:237,d7:5,t7:t}, {s7:21.5,f7:-1,d7:5,t7:t}, {s7:21.5,f7:237,d7:5,t7:'soon'}]) {
    const r = run(rv(10), nexts, bad);
    const s = JSON.stringify(r.states);
    if (s.includes('null') || s.includes('NaN')) throw new Error('bad interval from ' + JSON.stringify(bad) + ': ' + s);
    if (JSON.stringify(r.states) !== JSON.stringify(boot.states)) throw new Error('bad stored state not ignored: ' + JSON.stringify(bad));
    if (!(r.customData.good.s7 > 0)) throw new Error('no valid state stored after ' + JSON.stringify(bad));
  }
  console.log('stored values that are not positive numbers -> treated as no stored state: OK');
}
// Anki only accepts whole days and seconds. A fractional setting used to reach the
// states, and Anki then silently used its own intervals for the card.
{
  const t = Math.floor(Date.now()/1000) - 40*86400, cd = {s7:80,f7:900,d7:4,t7:t};
  const whole = n => { const x = n.review ? n.review.scheduledDays : (n.learning || n.relearning.learning).scheduledSecs; if (!Number.isInteger(x) || x < 1) throw new Error('not whole: ' + JSON.stringify(n)); return x; };
  for (const extra of [{maxInterval:30.5}, {maxInterval:0.4}, {minLearningSecs:90.5}, {maxInterval:30.5, fuzz:false}])
    for (const [cur, stored] of [[rv(40), cd], [{new:{position:1}}, {}]]) {
      const r = run(cur, [cur.new ? lrn : relrn, rv(40), rv(50), rv(60)], stored, extra);
      const got = ['again','hard','good','easy'].map(k => whole(r.states[k].normal));
      if (extra.maxInterval === 30.5 && !cur.new && got.slice(1).some(x => x > 30)) throw new Error('over the maximum: ' + got);
    }
  console.log('fractional maxInterval / minLearningSecs -> whole days and seconds: OK');
}
// The model equals the original Rust code: default, trained and extreme parameters.
const rust = JSON.parse(fs.readFileSync(require('path').join(__dirname, 'fsrs_rs_values.json'), 'utf8')).cases;
{
  const F = new Function(core + ';return FSRS7')();
  let n = 0;
  for (const c of rust) {
    let st = null;
    c.answers.forEach(([days, r], i) => {
      st = F.step(c.params, st, days, r);
      [st.s, st.f, st.d, F.interval(c.params, st, c.retention)].forEach((x, j) => {
        const want = c.expected[4*i + j];
        if (Math.abs(x - want) > 0.004*Math.abs(want) + 1e-5) throw new Error(`fsrs-rs says ${want}, not ${x}: ${JSON.stringify(c)} answer ${i} value ${j}`);  // Rust counts with 32 bits
        n++;
      });
    });
  }
  console.log(`same as fsrs-rs: ${n} values: OK`);
}
// Random cards of every kind with those parameters: always whole, allowed intervals, states
// that are numbers, at most 100 bytes, and no answer sooner than the one below it.
{
  let a = 7;
  const R = () => {a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296;};
  const pick = list => list[Math.floor(R()*list.length)], now = Math.floor(Date.now()/1000), names = ['again', 'hard', 'good', 'easy'];
  const said = [], real = console.error; console.error = (...x) => said.push(x.join(' '));
  let ordered = 0;
  for (let i = 0; i < 20000; i++) {
    const ms = R() < 0.7 ? {memoryState: {stability: Math.exp(R()*17 - 7), difficulty: 1 + R()*9}} : {}, d = Math.max(1, Math.round(Math.exp(R()*8)));
    const review = (days, past) => ({review: {scheduledDays: days, elapsedDays: past, easeFactor: 2.5, lapses: 1, leeched: false, ...ms}});
    const steps = secs => ({remainingSteps: 1, scheduledSecs: 600, elapsedSecs: secs, ...ms}), learning = secs => ({learning: steps(secs)});
    const relearning = secs => ({relearning: {review: review(d, d).review, learning: steps(secs)}});
    const secs = pick([0, 5, 600, 80000, 86400*3, 2**32 - 300]), kind = pick(['new', 'learning', 'review', 'relearning']);
    const cur = {new: {new: {position: 1}}, learning: learning(secs), review: review(d, pick([0, 1, d, d*3])), relearning: relearning(secs)}[kind];
    const next = kind === 'review' ? [pick([review(1, 0), relearning(0)]), review(d, 0), review(d + 1, 0), review(d + 2, 0)]
      : kind === 'relearning' ? [relearning(0), relearning(0), pick([relearning(0), review(d, 0)]), review(d + 1, 0)] : [learning(0), learning(0), pick([learning(0), review(1, 0)]), review(4, 0)];
    const num = (from, to) => +Math.exp(from + R()*(to - from)).toPrecision(5);
    const cd = R() < 0.3 ? {} : {s7: num(-8, 10), f7: num(-8, 10), d7: +(1 + R()*9).toPrecision(5), t7: Math.round(now - pick([0, 60, 3000, 80000, 86400*d, -500]))};
    if (R() < 0.2) cd.v = 'x'.repeat(Math.floor(R()*70));
    const extra = {params: pick(rust).params, retention: 0.5 + Math.round(R()*49)/100, fuzz: R() < 0.7, maxInterval: pick([1, 7, 365, 36500]), minLearningSecs: pick([1, 60, 600]), fsrsLearningSteps: R() < 0.7};
    const r = run(cur, JSON.parse(JSON.stringify(next)), cd, extra), days = {}, all = JSON.stringify([kind, cd, extra, r.states]);
    for (const k of names) {
      const n = r.states[k].normal, L = n.learning || (n.relearning && n.relearning.learning), rv = n.review;
      const x = rv ? rv.scheduledDays : L.scheduledSecs;
      if (!Number.isInteger(x) || x < 1 || x > (rv ? extra.maxInterval : 86400)) throw new Error(k + ': interval ' + x + ' ' + all);
      if (JSON.stringify(r.states[k]).includes('null') || JSON.stringify(r.customData[k]).includes('null') || JSON.stringify(r.customData[k]).length > 100) throw new Error(k + ': ' + JSON.stringify(r.customData[k]) + all);
      days[k] = rv ? x : x/86400;
    }
    if (days.hard > days.good || days.good > days.easy) throw new Error('order: ' + JSON.stringify(days) + all);
    if (extra.fsrsLearningSteps && kind !== 'review') {
      if (days.again > days.hard) throw new Error('order: ' + JSON.stringify(days) + all);
      ordered++;
    }
  }
  console.error = real;
  if (said.length || ordered < 5000) throw new Error(`${ordered} ${said[0]}`);
  // parameters trained on simulated answers for which FSRS-7 itself says Hard 28, Good 14, Easy 7 minutes
  const mixed = [0.0703, 2.2838, 4.0013, 11.0171, 6.3813, 0.4759, 3.8787, 1.8079, 0.2839, 1.2277, 0.5964, 0.4173, 0.9313, 0.3636, 1.02, 1.3435, 1.0275, 3.9793, 0.0656, 0.0251, 1.7121, 0.3923, 1.3937, 0.2176, 0.0642, 0.2043, 0.6313, 0.2216, 0.6352, 0.1584, 0.6935, 0.0821, 0.3254, 0.3352];
  const r = run({relearning: {...relrn.relearning, learning: {...relrn.relearning.learning, elapsedSecs: 605}}}, [relrn, relrn, rv(1), rv(4)].map(x => JSON.parse(JSON.stringify(x))),
                {s7: 0.008198, f7: 0.0001, d7: 7.9577, t7: now - 605}, {params: mixed, retention: 0.9, fsrsLearningSteps: true});
  const secs = names.slice(1).map(k => r.states[k].normal.relearning.learning.scheduledSecs);
  if (!(secs[0] > 1000 && secs[0] === secs[1] && secs[1] === secs[2])) throw new Error('mixed up: ' + secs);
  console.log(`20000 random cards, ${ordered} ordered on every button: OK`);
}
// Damaged parameters: Anki's own intervals and a message, not NaN or wrong intervals.
{
  const said = [], real = console.error; console.error = (...x) => said.push(x.join(' '));
  for (const params of [P.slice(0, 10), undefined, null, [], P.map((x, i) => i === 24 ? null : x), P.map((x, i) => i === 3 ? NaN : x), P.map(String)]) {
    const r = run(rv(10), [relrn, rv(9), rv(12), rv(20)].map(x => JSON.parse(JSON.stringify(x))), {}, {params});
    if (r.states.good.normal.review.scheduledDays !== 12 || JSON.stringify(r.customData.good) !== '{}') throw new Error('damaged parameters used: ' + params);
  }
  console.error = real;
  if (said.length !== 7 || !said[0].includes('damaged parameters')) throw new Error(said.join());
  console.log("damaged parameters -> Anki's own intervals: OK");
}
// The label on the card: there when FSRS-7 schedules it, and never in the way of scheduling.
{
  const copy = x => JSON.parse(JSON.stringify(x)), nexts = [relrn, rv(9), rv(12), rv(20)], state = {s7:21.5,f7:237,d7:5,t7:Math.floor(Date.now()/1000)-10*86400};
  const go = (extra, cd) => run(rv(10), copy(nexts), cd || state, extra);
  const plain = go({fuzz:false}), all = [], said = [], real = console.error;
  const texts = () => all.map(e => e.textContent).join('|');
  const body = {appendChild: e => { e.parentNode = body; all.push(e); }, removeChild: e => all.splice(all.indexOf(e), 1)};
  const page = {body, getElementById: id => all.find(e => e.id === id) || null, createElement: () => ({style: {}, setAttribute() {}, kids: [], own: '', appendChild(e) { this.kids.push(e); },
    set textContent(x) { this.own = x; this.kids = []; }, get textContent() { return this.own + this.kids.map(e => e.textContent).join(''); }})};
  const same = (r, what) => { if (JSON.stringify([r.states, r.customData]) !== JSON.stringify([plain.states, plain.customData])) throw new Error('label changed scheduling: ' + what); };
  const label = (want, what) => { if (texts() !== want) throw new Error(`label ${what}: "${texts()}" instead of "${want}"`); };
  const clock = Date.now, at = clock(); Date.now = () => at; // the same second for all
  plain.customData = go({fuzz:false}).customData;
  global.document = page;
  console.error = (...x) => said.push(x.join(' '));
  same(go({fuzz:false}), 'on'); label('FSRS-7 \u2713', 'on');
  same(go({fuzz:false}), 'again'); label('FSRS-7 \u2713', 'only one');
  go({onlyListedDecks:true}); label('', 'gone in a deck FSRS-7 leaves to Anki');
  go({}); go({enabled:false}); label('', 'gone when off');
  go({}); same(go({fuzz:false, showLabel:false}), 'switched off'); label('', 'switched off');
  const bad = go({params:[1]}); label('FSRS-7 \u2717 Anki\u2019s own interval', 'after an error');
  if (bad.states.good.normal.review.scheduledDays !== 12) throw new Error('not Anki\'s interval');
  if (said.length !== 1) throw new Error(said.join());
  go({}); label('FSRS-7 \u2713', 'right again');
  // the check mark is green if FSRS-7 chose the date the card has now
  const green = () => all[0].kids.filter(e => e.style.cssText.includes('color')).map(e => e.textContent).join();
  const shown = (want, what, cur, cd, extra) => { run(cur, copy(nexts), cd, extra); if (green() !== (want ? '\u2713' : '')) throw new Error('green check mark: ' + what); };
  shown(false, 'FSRS-7 only knows the card', rv(10), state);
  shown(true, 'its interval', rv(10), {...state, i7: 10});
  shown(true, 'answered late', rv(10, 15), {...state, t7: state.t7 - 5*86400, i7: 10});
  shown(false, 'rescheduled by something else', rv(12), {...state, i7: 10});
  shown(false, 'an answer FSRS-7 has not seen', rv(10, 3), {...state, i7: 10});
  shown(false, 'a learning delay before, a review card now', rv(10), {...state, i7: 0});
  shown(true, 'learning', lrn, {...state, t7: Math.floor(at / 1000), i7: 0});
  shown(true, 'relearning', relrn, {...state, t7: Math.floor(at / 1000), i7: 0});
  shown(false, 'learning by steps', lrn, {...state, t7: Math.floor(at / 1000)});
  shown(false, 'reset', {new: {position: 1}}, {...state, i7: 0});
  shown(true, 'with details', rv(10), {...state, i7: 10}, {showDetails: true});
  if (!texts().startsWith('FSRS-7 \u2713\nD: ')) throw new Error('green with details: ' + texts());
  for (const steps of [true, false]) { // what every answer leaves behind
    const r = go({fsrsLearningSteps: steps}, {...state, i7: 10});
    for (const k of ['again', 'hard', 'good', 'easy']) {
      const n = r.states[k].normal, want = n.review ? n.review.scheduledDays : steps ? 0 : undefined;
      if (r.customData[k].i7 !== want) throw new Error(`i7 after ${k}: ${r.customData[k].i7} instead of ${want}`);
    }
  }
  const full = go({}, {...state, i7: 10, n: 'x'.repeat(35)}).customData.good;
  if (full.i7 !== undefined || !full.s7) throw new Error('no room: the state stays, the mark goes ' + JSON.stringify(full));
  // difficulty and the two stabilities under it: only when asked for, the card's values before the answer
  const F = new Function(core + '; return FSRS7;')(), d = {fuzz:false, showDetails:true};
  same(go(d), 'details');
  if (!/^FSRS-7 \u2713\nD: 44%  L: \d+d  S: \d+m$/.test(texts())) throw new Error('details: ' + texts());
  for (const [days, want] of [[32/86400, '32s'], [26/1440, '26m'], [0.3, '7.2h'], [0.7, '17h'], [3.04, '3.0d'], [45.4, '45d'], [900, '2.5y'], [36500, '100y']]) {
    const k = days / F.apart(P, {s: 1, f: 1, d: 5}).long; // the long-term one grows in step with s
    go(d, {...state, s7: k, d7: 5});
    if (!texts().includes(`  L: ${want}  S:`)) throw new Error(`${want}: ${texts()}`);
  }
  // each one alone: a model with only that memory has it as its 90% interval
  let most = 0;
  for (let i = 0; i < 3000; i++) {
    const w = P.map((x, j) => j < 23 ? x : x * (0.8 + 0.4 * Math.random())), m = {s: Math.exp(-7 + 14 * Math.random()), f: Math.exp(-7 + 14 * Math.random()), d: 1 + 9 * Math.random()};
    w[26] = 0.9 + 0.08 * Math.random();
    const two = F.apart(w, m), long = [...w], short = [...w]; long[27] = 0; short[28] = 0;
    for (const [got, only] of [[two.long, long], [two.short, short]]) {
      if (got < 1e-9 || got > 36000) continue;
      most = Math.max(most, Math.abs(F.interval(only, m, 0.9 * (1 - 2e-5) + 1e-5) / got - 1));
    }
    const all = F.interval(w, m, 0.9 * (1 - 2e-5) + 1e-5);
    if (all < Math.min(two.long, two.short) * (1 - 1e-6) || all > Math.max(two.long, two.short) * (1 + 1e-6)) throw new Error('not between: ' + JSON.stringify([two, all]));
  }
  if (!(most < 1e-6)) throw new Error('long and short: off by ' + most);
  go(d, {}); if (!/^FSRS-7 \u2713\nD: 57%  L: /.test(texts())) throw new Error('from Anki\'s memory state: ' + texts());
  run({new: {position: 1}}, copy([lrn, lrn, lrn, rv(4)]), {}, d); label('FSRS-7 \u2713\nNew card', 'on a new card');
  go({...d, params: [1]}); label('FSRS-7 \u2717 Anki\u2019s own interval', 'no numbers after an error'); said.pop();
  go({...d, showLabel: false}); label('', 'details without the label');
  for (const broken of [{}, {body: null}, {body: {}, getElementById() { throw new Error('x'); }}, {body: {}, getElementById: () => null, createElement: () => null}, null]) {
    global.document = broken;
    same(go({fuzz:false}), 'broken page');
  }
  if (said.length !== 1) throw new Error('a missing label is no error: ' + said.join());
  delete global.document; console.error = real; Date.now = clock;
  console.log('label on the card, scheduling the same with and without: OK');
}
