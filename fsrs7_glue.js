// Card-state customizer glue. Runs in Anki's "custom scheduling" hook on every
// client (desktop, AnkiDroid, AnkiMobile, AnkiWeb). Globals provided by Anki:
// states, customData, ctx (states use proto3 JSON: camelCase, oneof = key).
(function () {
  var C = FSRS7_CONFIG;
  if (!C || !C.enabled) return;
  var w = C.params;

  function deckRule(name) {
    var best = null;
    for (var i = 0; i < (C.decks || []).length; i++) {
      var r = C.decks[i];
      if (name === r.deck || name.indexOf(r.deck + "::") === 0) {
        if (!best || r.deck.length > best.deck.length) best = r;
      }
    }
    return best;
  }
  var rule = deckRule(ctx.deckName || "");
  if (C.onlyListedDecks && !rule) return;
  var dr = rule && rule.retention ? rule.retention : C.retention;
  if (rule && rule.params && rule.params.length === 34) w = rule.params;
  var maxIvl = C.maxInterval || 36500;
  var minSecs = C.minLearningSecs || 60;

  // ----- access to the "normal" part of a state, also inside filtered decks
  function holder(s) {
    if (!s) return null;
    if (s.normal) return { obj: s, key: "normal" };
    if (s.filtered && s.filtered.rescheduling)
      return { obj: s.filtered.rescheduling, key: "originalState" };
    return null; // preview filtered deck: no rescheduling, leave alone
  }
  function kind(n) {
    if (!n) return null;
    if (n.review) return "review";
    if (n.relearning) return "relearning";
    if (n.learning) return "learning";
    if (n.new) return "new";
    return null;
  }

  var now = Math.floor(Date.now() / 1000);
  var cur = customData.good; // pre-filled with the card's stored custom data
  var curH = holder(states.current);
  if (!curH) return;
  var curN = curH.obj[curH.key];
  var curKind = kind(curN);
  var curReview = curN.review || (curN.relearning && curN.relearning.review) || null;
  var prev = null, elapsed = 0;

  if (cur.s7 !== undefined && cur.f7 !== undefined && cur.d7 !== undefined && cur.t7 !== undefined) {
    prev = { s: +cur.s7, f: +cur.f7, d: +cur.d7 };
    elapsed = Math.max(0, (now - +cur.t7) / 86400);
  } else if (curKind !== "new") {
    // Reviewed before the add-on (or before a rebuild reached this card):
    // bootstrap from Anki's memory state or from the current interval.
    var ms = (curReview && curReview.memoryState) ||
      (curN.learning && curN.learning.memoryState) ||
      (curN.relearning && curN.relearning.learning && curN.relearning.learning.memoryState) || null;
    if (ms && ms.stability > 0) prev = FSRS7.fromS90(w, ms.stability, ms.difficulty || 5);
    else if (curReview) prev = FSRS7.fromS90(w, Math.max(curReview.scheduledDays, 1), 5);
    else prev = FSRS7.fromS90(w, 0.5, 5);
    if (curReview) elapsed = Math.max(0, curReview.elapsedDays);
    else if (curN.learning) elapsed = (curN.learning.elapsedSecs || 0) / 86400;
  }
  function rnd(x) { return +x.toPrecision(5); }

  // Anki-like fuzz, deterministic per card via ctx.seed.
  function fuzz(ivl) {
    if (!C.fuzz || ivl < 2.5) return Math.round(ivl);
    var ranges = [[2.5, 7, 0.15], [7, 20, 0.1], [20, Infinity, 0.05]];
    var delta = 1;
    for (var i = 0; i < ranges.length; i++) {
      var r = ranges[i];
      delta += r[2] * Math.max(Math.min(ivl, r[1]) - r[0], 0);
    }
    var lo = Math.max(2, Math.round(ivl - delta)), hi = Math.round(ivl + delta);
    var x = Math.sin((ctx.seed || 0) + 1) * 10000; x = x - Math.floor(x);
    return Math.floor(lo + x * (hi - lo + 1));
  }

  function reviewTemplate(n) {
    var src = n.review || (n.relearning && n.relearning.review) || curReview || {};
    return {
      scheduledDays: 1,
      elapsedDays: src.elapsedDays || 0,
      easeFactor: src.easeFactor || 2.5,
      lapses: src.lapses || 0,
      leeched: !!src.leeched,
    };
  }

  var names = ["again", "hard", "good", "easy"], days = {};
  for (var i = 0; i < 4; i++) {
    var nm = names[i], rating = i + 1;
    var next = FSRS7.step(w, prev, elapsed, rating);
    var cd = customData[nm];
    cd.s7 = rnd(next.s); cd.f7 = rnd(next.f); cd.d7 = rnd(next.d); cd.t7 = now;

    var h = holder(states[nm]);
    if (!h) continue;
    var n = h.obj[h.key], k = kind(n);
    var mem = { stability: FSRS7.interval(w, next, 0.9), difficulty: next.d };
    var ivl = FSRS7.interval(w, next, dr);

    if (C.fsrsLearningSteps !== false && (k === "learning" || k === "relearning" ||
        (k === "review" && rating === 1))) {
      if (ivl >= 1) {
        // graduate (or stay in review after a lapse) with an FSRS-7 interval
        var rv = reviewTemplate(n);
        rv.memoryState = mem;
        n = { review: rv };
      } else {
        var secs = Math.max(minSecs, Math.round(ivl * 86400));
        var ln = { remainingSteps: 1, scheduledSecs: secs, elapsedSecs: 0, memoryState: mem };
        if (k === "learning" || curKind === "new" || curKind === "learning") n = { learning: ln };
        else {
          var back = reviewTemplate(n);
          back.memoryState = mem;
          n = { relearning: { review: back, learning: ln } };
        }
      }
      h.obj[h.key] = n;
      k = kind(n);
    }
    if (k === "review") {
      n.review.memoryState = mem;
      days[nm] = { st: n.review, ivl: Math.min(Math.max(fuzz(ivl), 1), maxIvl) };
    } else if (k === "learning") {
      n.learning.memoryState = mem;
    } else if (k === "relearning") {
      n.relearning.learning.memoryState = mem;
      n.relearning.review.memoryState = mem;
    }
  }
  // Keep hard <= good < easy like Anki does.
  if (days.hard && days.good && days.good.ivl <= days.hard.ivl) days.good.ivl = Math.min(days.hard.ivl + 1, maxIvl);
  if (days.good && days.easy && days.easy.ivl <= days.good.ivl) days.easy.ivl = Math.min(days.good.ivl + 1, maxIvl);
  for (var key in days) days[key].st.scheduledDays = days[key].ivl;
})();
