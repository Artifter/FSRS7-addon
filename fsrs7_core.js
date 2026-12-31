// FSRS-7 core, ported 1:1 from open-spaced-repetition/fsrs-rs src/model_v7.rs
// (rev 9fb03928, the revision pinned by JSchoreels/anki). Pure ES5-ish JS so it
// runs in every Anki client's custom-scheduling engine.
var FSRS7 = (function () {
  var S_MIN = 0.0001, S_MAX = 36500, D_MIN = 1, D_MAX = 10;
  function clamp(x, a, b) { return Math.min(Math.max(x, a), b); }

  function initDifficulty(w, r) { return w[4] - Math.exp(w[5] * (r - 1)) + 1; }

  function nextDifficulty(w, d, r, ret) {
    var dd = -w[6] * (r - 3);
    if (r === 1) dd *= ret + 0.1;
    var nd = d + (10 - d) * dd / 9;
    return clamp(initDifficulty(w, 4) * 0.01 + nd * 0.99, D_MIN, D_MAX);
  }

  function stabilityForSet(w, s, d, ret, r, k) {
    var hard = r === 2 ? w[k + 6] : 1, easy = r === 4 ? w[k + 7] : 1;
    var sFail = w[k + 3] * (Math.pow(s + 1, w[k + 4]) - 1) * Math.exp((1 - ret) * w[k + 5]);
    var pls = Math.min(s, sFail);
    var sinc = Math.exp(w[k] - 1.5) * (11 - d) * Math.pow(s, -w[k + 1]) *
      (Math.exp((1 - ret) * w[k + 2]) - 1) * hard * easy + 1;
    var out = r > 1 ? Math.max(pls, s * sinc) : pls;
    return clamp(out, S_MIN, S_MAX);
  }

  function fastRecall(w, t, sf) {
    sf = clamp(sf, S_MIN, S_MAX);
    var dec = -clamp(w[23] * Math.pow(sf, w[33] - 0.3), 0.01, 0.95);
    var f1 = Math.exp(Math.min(Math.log(w[25]) / dec, 60)) - 1;
    return Math.pow(1 + f1 * (Math.max(t, 0) / sf), dec);
  }

  // Retrievability of state {s, f, d} after t days (t may be fractional).
  function retrievability(w, t, st) {
    t = Math.max(t, 0);
    var s = Math.max(st.s, S_MIN), sf = Math.max(st.f, S_MIN), d = clamp(st.d, D_MIN, D_MAX);
    var r1 = fastRecall(w, t, sf);
    var dec2 = -clamp(w[24], 0.01, 0.95);
    var f2 = Math.pow(w[26], 1 / dec2) - 1;
    var dts = Math.exp((d - 5) * (w[32] - 0.3));
    var r2 = Math.pow(1 + f2 * dts * (t / s), dec2);
    var w1 = w[27] * Math.pow(sf, -w[29]);
    var w2 = w[28] * Math.pow(s, w[30]) * Math.exp((d - 5) * (w[31] - 0.5));
    return ((w1 * r1 + w2 * r2) / (w1 + w2)) * (1 - 2e-5) + 1e-5;
  }

  function initState(w, r) {
    var s = clamp(w[r - 1], S_MIN, S_MAX);
    return { s: s, f: clamp(s * 0.8, S_MIN, S_MAX), d: clamp(initDifficulty(w, r), D_MIN, D_MAX) };
  }

  // State after answering `r` (1-4) `t` days after the previous review.
  // st === null means a new card.
  function step(w, st, t, r) {
    if (!st) return initState(w, r);
    st = { s: clamp(st.s, S_MIN, S_MAX), f: clamp(st.f, S_MIN, S_MAX), d: clamp(st.d, D_MIN, D_MAX) };
    t = Math.max(t, 0);
    var ret = retrievability(w, t, st);
    var ns = stabilityForSet(w, st.s, st.d, ret, r, 7);
    var nf = stabilityForSet(w, st.f, st.d, fastRecall(w, t, st.f), r, 15);
    if (r === 1) nf = Math.min(nf, ns * 0.8);
    return { s: ns, f: clamp(nf, S_MIN, S_MAX), d: nextDifficulty(w, st.d, r, ret) };
  }

  // Days until retrievability falls to `dr` (bisection; robust and cheap).
  function interval(w, st, dr) {
    dr = clamp(dr, 0.0001, 0.9999);
    var lo = 0, hi = Math.max(st.s, st.f, 1);
    while (retrievability(w, hi, st) > dr && hi < S_MAX) hi = Math.min(hi * 2, S_MAX);
    for (var i = 0; i < 60; i++) {
      var mid = (lo + hi) / 2;
      if (retrievability(w, mid, st) > dr) lo = mid; else hi = mid;
    }
    return clamp((lo + hi) / 2, 0, S_MAX);
  }

  // The desired retention for one card if it rises with stability: 3 points more for ten
  // times the long-term stability, `dr` itself at 50. Never pushed below 60% or above 97%.
  function rising(dr, st) {
    return clamp(dr + 0.03 * Math.log(Math.max(st.s, 0.01) / 50) / Math.LN10, Math.min(dr, 0.6), Math.max(dr, 0.97));
  }

  // Days until each of the two memories alone falls to 90%. The state's own numbers
  // can't be compared: at t = s the slow curve is at w[26], at t = f the fast one at w[25].
  function apart(w, st) {
    var s = clamp(st.s, S_MIN, S_MAX), sf = clamp(st.f, S_MIN, S_MAX), d = clamp(st.d, D_MIN, D_MAX);
    var slow = -clamp(w[24], 0.01, 0.95), fast = -clamp(w[23] * Math.pow(sf, w[33] - 0.3), 0.01, 0.95);
    function days(dec, base, s) {
      var factor = Math.exp(Math.min(Math.log(base) / dec, 60)) - 1;
      return clamp(s * (Math.pow(0.9, 1 / dec) - 1) / factor, 0, S_MAX);
    }
    return { long: days(slow, w[26], s / Math.exp((d - 5) * (w[32] - 0.3))), short: days(fast, w[25], sf) };
  }

  // Build a state whose 90% interval equals `s90`, keeping the initial
  // slow/fast shape (like fsrs-rs memory_state_from_sm2 + scale).
  function fromS90(w, s90, d) {
    s90 = clamp(s90, S_MIN, S_MAX);
    var base = { s: 1, f: 0.8, d: clamp(d || 5, D_MIN, D_MAX) };
    var lo = Math.log(S_MIN), hi = Math.log(S_MAX * 10);
    for (var i = 0; i < 60; i++) {
      var m = (lo + hi) / 2, k = Math.exp(m);
      var st = { s: clamp(k, S_MIN, S_MAX), f: clamp(0.8 * k, S_MIN, S_MAX), d: base.d };
      // recall already below 90% at s90 means the state's 90% interval is shorter
      if (retrievability(w, s90, st) < 0.9) lo = m; else hi = m;
    }
    var kk = Math.exp((lo + hi) / 2);
    return { s: clamp(kk, S_MIN, S_MAX), f: clamp(0.8 * kk, S_MIN, S_MAX), d: base.d };
  }

  return { step: step, interval: interval, rising: rising, retrievability: retrievability, fromS90: fromS90, apart: apart };
})();
