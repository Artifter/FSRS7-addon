// Card-state customizer glue. Runs in Anki's "custom scheduling" hook on every
// client that supports custom scheduling (desktop, AnkiDroid, AnkiMobile).
// Globals provided by Anki:
// states, customData, ctx (states use proto3 JSON: camelCase, oneof = key).
(function () {
  // All or nothing: if anything below fails, put back Anki's own states and
  // customData, so the answer is scheduled exactly as Anki would and any code
  // after this block still runs.
  var names4 = ["again", "hard", "good", "easy"];
  var backup = JSON.stringify({ states: states, customData: customData });
  var label = "", card = null;
  try {
    card = fsrs7Schedule();
    if (card) label = "FSRS-7 \u2713";
  } catch (e) {
    label = "FSRS-7 \u2717 Anki\u2019s own interval";
    var b = JSON.parse(backup);
    for (var i = 0; i < names4.length; i++) {
      states[names4[i]] = b.states[names4[i]];
      customData[names4[i]] = b.customData[names4[i]];
    }
    if (typeof console !== "undefined" && console.error) console.error("FSRS-7 Sync:", e);
    if (typeof window !== "undefined") window.fsrs7SyncError = String(e); // shown by the add-on
  }
  try {
    if (card && FSRS7_CONFIG.showDetails) label += "\n" + fsrs7Details(card);
    fsrs7Label(label, card && card.ours);
  } catch (e) {} // only decoration: the answer is scheduled all the same
})();

// A small faint label in the corner of the card, on every device: whether FSRS-7
// schedules the card being shown. None on cards it leaves to Anki. `ours`: FSRS-7 also
// chose the date the card has come back on, so the check mark is green.
function fsrs7Label(text, ours) {
  if (typeof document === "undefined" || !document.body) return;
  var el = document.getElementById("fsrs7-sync-label");
  if (!text || FSRS7_CONFIG.showLabel === false) {
    if (el) el.parentNode.removeChild(el);
    return;
  }
  if (!el) {
    el = document.createElement("div");
    el.id = "fsrs7-sync-label";
    el.setAttribute("aria-hidden", "true"); // not read out with every card
    el.style.cssText = "position:fixed;right:8px;bottom:5px;margin:0;font:11px/1.2 sans-serif;color:inherit;" +
      "direction:ltr;text-align:right;white-space:pre;pointer-events:none;-webkit-user-select:none;user-select:none";
    document.body.appendChild(el); // outside the card's own text, which Anki replaces
  }
  el.textContent = "";
  function add(part, style) {
    var span = document.createElement("span");
    span.textContent = part;
    span.style.cssText = style;
    el.appendChild(span);
  }
  var faint = "opacity:.45", at = ours ? text.indexOf("\u2713") : -1;
  if (at < 0) return add(text, faint);
  add(text.slice(0, at), faint);
  add("\u2713", "color:#2e9d4f;font-weight:bold"); // readable on light and dark cards
  add(text.slice(at + 1), faint);
}

// The card before this answer, in the style of FSRS Helper: difficulty, long-term
// and short-term stability. The same numbers as in "FSRS-7 card info".
function fsrs7Details(card) {
  if (!card.state) return "New card";
  function time(days) {
    var secs = days * 86400;
    if (secs < 60) return Math.max(1, Math.round(secs)) + "s";
    if (secs < 3600) return Math.round(secs / 60) + "m";
    var x = days < 1 ? days * 24 : days < 365 ? days : days / 365;
    return (x < 10 ? x.toFixed(1) : Math.round(x)) + (days < 1 ? "h" : days < 365 ? "d" : "y");
  }
  var two = FSRS7.apart(card.w, card.state);
  return "D: " + Math.round((card.state.d - 1) / 9 * 100) + "%  L: " + time(two.long) + "  S: " + time(two.short);
}

function fsrs7Schedule() {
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
  for (var p = 0; p < 34; p++) {
    // with a damaged value every interval would be wrong or NaN, without an error
    if (typeof (w || [])[p] !== "number" || !isFinite(w[p])) throw new Error("damaged parameters");
  }
  // ctx.seed is a uint64: a BigInt in Anki's reviewer (protobuf-es), maybe a
  // number or string elsewhere. Mixing a BigInt with numbers throws, so take
  // its last digits as a plain number.
  var seed = ctx.seed === undefined || ctx.seed === null ? 0 : Number(String(ctx.seed).slice(-9)) || 0;
  // Anki only accepts whole days and seconds: with a fraction it would drop
  // everything this script did and use its own intervals, without a message.
  var maxIvl = Math.max(1, Math.floor((rule && rule.maxInterval) || C.maxInterval || 36500));
  var minSecs = Math.max(1, Math.ceil(C.minLearningSecs || 60));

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
  var inFiltered = !!states.current.filtered;
  var prev = null, elapsed = 0;

  // only real positive numbers count as a stored state (anything else was
  // written by some other tool, and would make every interval NaN)
  function pos(x) { var v = +x; return x !== undefined && x !== null && isFinite(v) && v > 0; }
  var stored = pos(cur.s7) && pos(cur.f7) && pos(cur.d7) && pos(cur.t7);
  // Days since the last answer of a card in (re)learning, as Anki sees it (the
  // review part of a relearning card only holds the interval). Anki takes them
  // from the due time and the deck's steps, not from this script's delays. On a
  // card shown early that can be below zero, which becomes about 136 years in
  // Anki's unsigned number; "| 0" makes it negative again.
  var step = curN.learning || (curN.relearning && curN.relearning.learning) || null;
  var stepDays = step ? Math.max(0, step.elapsedSecs | 0) / 86400 : 0;
  // A stored state older than the card's last answer (answered where this
  // script didn't run) would skip that answer, even a lapse. Anki's memory state,
  // used instead below, has seen it. With FSRS on, Anki keeps a review card's
  // interval and due date in step with its last answer, so elapsedDays shows it.
  // Two days of tolerance: this script's delays (under a day) and Hard on a step
  // of days both make Anki's number too small, and it can count whole days. A
  // learning card that got a date by hand has interval 0: then the days are unknown.
  var seen = step ? stepDays : curN.review && curN.review.memoryState && curN.review.scheduledDays ? curN.review.elapsedDays : null;
  // With own steps, Hard on the first one waits longer than the step, which is what
  // Anki counts with (1d 7d: 4 days).
  var hardH = step && holder(states.hard), hardN = hardH && hardH.obj[hardH.key];
  var hardStep = hardN && (hardN.learning || (hardN.relearning && hardN.relearning.learning));
  var longer = hardStep ? Math.max(0, hardStep.scheduledSecs - step.scheduledSecs) / 86400 : 0;
  if (stored && seen !== null && (now - +cur.t7) / 86400 > seen + Math.max(2, longer + 1)) stored = false;
  // i7 is the interval FSRS-7 gave the card (0: a learning delay). If the card still has it,
  // its date is FSRS-7's. Whatever else changes the date changes the interval too.
  var ours = stored && curKind !== "new" && cur.i7 !== undefined && cur.i7 !== null &&
    +cur.i7 === (curN.review ? curN.review.scheduledDays : 0);
  if (curKind === "new") {
    prev = null; // also after "Reset": a stored state from before no longer applies
  } else if (stored) {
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
    if (step) elapsed = stepDays;
    else if (curReview) elapsed = Math.max(0, curReview.elapsedDays);
  }
  // Anki refuses an answer whose customData is over 100 bytes (UTF-8, as
  // serialized). Other tools keep keys there too (FSRS Helper adds "v"), so
  // store with fewer digits if needed, and leave our keys out as a last resort:
  // the next answer then starts again from Anki's own data.
  function utf8len(str) { return encodeURIComponent(str).replace(/%[0-9A-F]{2}/gi, "x").length; }
  function storeState(cd, st) {
    delete cd.i7; // of the answer before
    var digits = [5, 4, 3];
    for (var i = 0; i < digits.length; i++) {
      cd.s7 = +st.s.toPrecision(digits[i]); cd.f7 = +st.f.toPrecision(digits[i]);
      cd.d7 = +st.d.toPrecision(digits[i]); cd.t7 = now;
      if (utf8len(JSON.stringify(cd)) <= 100) return;
    }
    delete cd.s7; delete cd.f7; delete cd.d7; delete cd.t7;
  }

  // Only if there is room: the state matters more.
  function markOurs(cd, ivl) {
    if (cd.s7 === undefined) return;
    cd.i7 = ivl;
    if (utf8len(JSON.stringify(cd)) > 100) delete cd.i7;
  }

  // The days around an interval that are close enough, as in Anki.
  function around(ivl) {
    if (ivl < 2.5) return [Math.round(ivl), Math.round(ivl)];
    var ranges = [[2.5, 7, 0.15], [7, 20, 0.1], [20, Infinity, 0.05]];
    var delta = 1;
    for (var i = 0; i < ranges.length; i++) {
      var r = ranges[i];
      delta += r[2] * Math.max(Math.min(ivl, r[1]) - r[0], 0);
    }
    return [Math.max(2, Math.round(ivl - delta)), Math.round(ivl + delta)];
  }
  // One of these days, always the same for the same card and answer.
  var x = Math.sin(seed + 1) * 10000; x = x - Math.floor(x);
  function fuzz(ivl, least) {
    if (!C.fuzz) return Math.round(ivl);
    var day = balanced(ivl, least), a = around(ivl);
    return day || Math.floor(a[0] + x * (a[1] - a[0] + 1));
  }

  // Load balancing by Anki's rules (rslib load_balancer.rs): busy days are unlikely,
  // easy days stay easier, and cards of one note keep apart. A script can't see how many
  // cards are due; on a computer the add-on counts them just before (balance.py). Without
  // that, or if it is about another card, nothing is balanced.
  function balanced(ivl, least) {
    var L = typeof window !== "undefined" && window.fsrs7Load;
    if (!L || L.seed !== String(ctx.seed) || Math.floor(ivl) > 90 || least > 90) return 0;
    least = Math.min(least, maxIvl);
    var a = around(Math.min(Math.max(ivl, least), maxIvl));
    var lo = Math.min(Math.max(a[0], least), maxIvl), hi = Math.min(Math.max(a[1], least), maxIvl);
    if (lo === hi && hi > 2 && hi < maxIvl) hi++;
    if (L.counts[hi] === undefined) return 0;
    var total = 0, share = 0, sum = 0, weights = [], d;
    function easy(d) { return L.easy[(L.weekday + d) % 7]; }
    for (d = lo; d <= hi; d++) { total += L.counts[d]; share += easy(d); }
    for (d = lo; d <= hi; d++) {
      var n = L.counts[d], e = easy(d), weight = 1;
      if (n) {
        // "Reduced": at most half as full as the other days
        if (e === 0.5) e = share - 0.5 <= 0 || n / 0.5 > (total - n) / (share - 0.5) ? 0.0001 : 1;
        weight = Math.pow(1 / n, 2.15) * Math.pow(1 / d, 3) * e;
        for (var j = 0; j < L.siblings.length; j++) {
          var apart = Math.abs(d - L.siblings[j]);
          if (apart < 5) weight *= apart ? apart / 5 : 0.000001;
        }
      }
      weights.push(weight);
      sum += weight;
    }
    if (!isFinite(sum) || !(sum > 0)) return 0;
    var left = x * sum;
    for (d = lo; d < hi; d++) {
      left -= weights[d - lo];
      if (left < 0) break;
    }
    return d;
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
  var names = ["again", "hard", "good", "easy"], days = {}, below = 0;
  for (var i = 0; i < 4; i++) {
    var nm = names[i], rating = i + 1;
    var next = FSRS7.step(w, prev, elapsed, rating);
    var cd = customData[nm];
    storeState(cd, next);

    var h = holder(states[nm]);
    if (!h) continue;
    var n = h.obj[h.key], k = kind(n);
    var mem = ankiMemory(n);
    var ivl = FSRS7.interval(w, next, C.risingRetention ? FSRS7.rising(dr, next) : dr);
    // Difficulty also shapes the forgetting curve, so with some parameters FSRS-7
    // gives a better answer a shorter interval. Where it decides every answer,
    // none may bring the card back sooner than the answer below it.
    if (stepsByFsrs && inSteps) ivl = below = Math.max(ivl, below);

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
      // In a filtered deck Anki keeps the cards that come back today and sends
      // the others home; it tells them apart by this wrapping.
      if (!inFiltered) h.obj[h.key] = n;
      else states[nm] = n.review ? { normal: n } : { filtered: { rescheduling: { originalState: n } } };
      k = kind(n);
      if (k !== "review") markOurs(cd, 0);
    }
    if (k === "review") {
      var worse = nm === "good" ? days.hard : nm === "easy" ? days.good : null;
      days[nm] = { st: n.review, ivl: Math.min(Math.max(fuzz(ivl, worse ? worse.ivl + 1 : 1), 1), maxIvl) };
    }
  }
  // The same for whole days: hard < good < easy, like Anki, up to the maximum.
  if (days.hard && days.good && days.good.ivl <= days.hard.ivl) days.good.ivl = Math.min(days.hard.ivl + 1, maxIvl);
  if (days.good && days.easy && days.easy.ivl <= days.good.ivl) days.easy.ivl = Math.min(days.good.ivl + 1, maxIvl);
  for (var key in days) {
    days[key].st.scheduledDays = days[key].ivl;
    markOurs(customData[key], days[key].ivl);
  }
  return { w: w, state: prev, ours: ours };
}
