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

  if (curKind === "new") {
    prev = null; // also after "Reset": a stored state from before no longer applies
  } else if (cur.s7 !== undefined && cur.f7 !== undefined && cur.d7 !== undefined && cur.t7 !== undefined) {
    prev = { s: +cur.s7, f: +cur.f7, d: +cur.d7 };
    elapsed = Math.max(0, (now - +cur.t7) / 86400);
  } else {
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

  // Anki's own memory state (FSRS-6 when FSRS is on, absent when off) is never
  // changed: it is what Anki writes into the review log, so leaving it alone
  // keeps the log identical to Anki's own and lets Anki's FSRS-6 tracking
  // continue in the background.
  function ankiMemory(n) {
    if (!n) return undefined;
    if (n.review) return n.review.memoryState;
    if (n.learning) return n.learning.memoryState;
    if (n.relearning) return n.relearning.review.memoryState || n.relearning.learning.memoryState;
    return undefined;
  }
  // Ease Anki would give a card graduating now (the deck's initial ease for
  // learning cards); Anki keeps updating ease as usual.
  function siblingEase() {
    for (var i = 0; i < 4; i++) {
      var hh = holder(states[["easy", "good", "hard", "again"][i]]);
      var nn = hh && hh.obj[hh.key];
      if (nn && nn.review && nn.review.easeFactor) return nn.review.easeFactor;
    }
    return 2.5;
  }
  function reviewTemplate(n, mem) {
    var src = n.review || (n.relearning && n.relearning.review) || curReview || null;
    var rv = {
      // Anki's own interval for after (re)learning; replaced by FSRS-7's below
      // whenever the card goes to review, and used by Anki only if the add-on
      // is removed while the card is still relearning.
      scheduledDays: src && src.scheduledDays ? src.scheduledDays : 1,
      elapsedDays: src ? src.elapsedDays || 0 : 0,
      easeFactor: src && src.easeFactor ? src.easeFactor : siblingEase(),
      lapses: src ? src.lapses || 0 : 0,
      leeched: src ? !!src.leeched : false,
    };
    if (mem) rv.memoryState = mem;
    return rv;
  }

  var stepsByFsrs = C.fsrsLearningSteps !== false;
  var inSteps = curKind === "new" || curKind === "learning" || curKind === "relearning";
  var names = ["again", "hard", "good", "easy"], days = {};
  for (var i = 0; i < 4; i++) {
    var nm = names[i], rating = i + 1;
    var next = FSRS7.step(w, prev, elapsed, rating);
    var cd = customData[nm];
    cd.s7 = rnd(next.s); cd.f7 = rnd(next.f); cd.d7 = rnd(next.d); cd.t7 = now;

    var h = holder(states[nm]);
    if (!h) continue;
    var n = h.obj[h.key], k = kind(n);
    var mem = ankiMemory(n);
    var ivl = FSRS7.interval(w, next, dr);

    // With FSRS-7 learning steps, FSRS-7 decides every answer on a new,
    // learning or relearning card, and Again on a review card: a delay under a
    // day keeps (or puts) the card in (re)learning, a day or more makes it a
    // review card. Hard/Good/Easy on review cards always stay in review.
    if (stepsByFsrs && (inSteps || k === "learning" || k === "relearning" ||
        (k === "review" && rating === 1))) {
      if (ivl >= 1) {
        // graduate (or stay in review after a lapse) with an FSRS-7 interval
        n = { review: reviewTemplate(n, mem) };
      } else {
        var secs = Math.max(minSecs, Math.round(ivl * 86400));
        var ln = { remainingSteps: 1, scheduledSecs: secs, elapsedSecs: 0 };
        if (mem) ln.memoryState = mem;
        if (k === "learning" || curKind === "new" || curKind === "learning") n = { learning: ln };
        else n = { relearning: { review: reviewTemplate(n, mem), learning: ln } };
      }
      h.obj[h.key] = n;
      k = kind(n);
    }
    if (k === "review") {
      days[nm] = { st: n.review, ivl: Math.min(Math.max(fuzz(ivl), 1), maxIvl) };
    }
  }
  // Keep hard <= good < easy like Anki does.
  if (days.hard && days.good && days.good.ivl <= days.hard.ivl) days.good.ivl = Math.min(days.hard.ivl + 1, maxIvl);
  if (days.good && days.easy && days.easy.ivl <= days.good.ivl) days.easy.ivl = Math.min(days.good.ivl + 1, maxIvl);
  for (var key in days) days[key].st.scheduledDays = days[key].ivl;
})();
