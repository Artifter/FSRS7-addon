# FSRS-7 Sync (Anki add-on)

Schedules reviews with **FSRS-7** in stock Anki (23.10+), and makes every synced
device (other desktops, AnkiDroid, AnkiMobile, AnkiWeb) use it too. Only the
desktop where you change settings needs the add-on.

## Setup
1. Build it with `./build.sh` and install `fsrs7_sync.ankiaddon` (double-click it, or Tools › Add-ons › Install from file).
2. Tools › FSRS-7 Sync › **Optimize parameters…** fits the 34 FSRS-7 parameters to
   your review history (or keep the fsrs-rs defaults).
3. Tools › FSRS-7 Sync › **Rebuild memory states from history…** Tick *Also move
   review cards' due dates* to put existing cards on FSRS-7 intervals right away.
4. **Sync.** Other devices pick everything up on their next sync.

Settings (Tools › FSRS-7 Sync › Settings…): desired retention, maximum interval,
fuzz, FSRS-7 learning steps on/off, minimum learning delay, and per-deck
overrides (`{"deck": "Japanese", "retention": 0.85, "params": [...]}`; subdecks
inherit them). The optimizer can fit any deck override separately.

## What it does
| Feature | How |
|---|---|
| FSRS-7 intervals on every device | FSRS-7 code + settings go into Anki's synced custom scheduling script (`cardStateCustomizer`), which all clients run |
| Per-card FSRS-7 state | card `customData`: `s7` slow stability, `f7` fast stability, `d7` difficulty, `t7` last answer (unix time); synced with the card |
| Learning steps | FSRS-7 sets learning/relearning delays from its own same-day model and decides when cards graduate (turn off with `"fsrsLearningSteps": false` to keep Anki's steps) |
| Card Info / browser / stats | every answer stores FSRS-7's 90% stability and difficulty as the card's Anki memory state, so Card Info and the built-in columns show FSRS-7 values on all devices. Desktop browser also gets exact *FSRS-7 Stability / Difficulty / Retrievability* columns |
| Parameters | built-in optimizer, following fsrs-rs's FSRS-7 training: recency-weighted log loss over all reviews (same-day included), L2 pull toward the defaults, Adam, fsrs-rs's parameter bounds, exact gradients. New parameters are kept only if they beat the current ones |
| Existing due dates | optional reschedule during the rebuild (last review + FSRS-7 interval, fuzzed) |

## Notes
- Built-in retrievability numbers (Card Info "Retrievability", R-based sorting) use
  Anki's single forgetting curve with FSRS-7's S90; it matches FSRS-7 exactly at
  90% and is close elsewhere. The add-on's browser column is exact.
- If you change FSRS settings in Anki's own deck options with "Reschedule cards on
  change", Anki recomputes its memory states with FSRS-6; run the rebuild again
  afterwards. The FSRS-7 state in customData is not affected.
- The optimizer runs in pure Python (Anki ships no numpy): about 0.4 ms per
  review per epoch, so 100k reviews × 5 epochs takes roughly 3–4 minutes. It
  samples up to `optimizerMaxReviews` reviews (default 200,000). fsrs-rs's
  optional scheduling penalties are not included.
- `fsrs7_core.js` / `fsrs7.py` are 1:1 ports of fsrs-rs `src/model_v7.rs`
  (rev 9fb03928, the revision JSchoreels/anki pins).

## Tests
`tests/` holds the checks run during development:
- `test_math.py ADDON_DIR`: Python port vs fsrs-rs reference values, dual-number
  gradients vs finite differences, optimizer on synthetic data.
- `test_script.js ADDON_DIR`: scheduler script with mocked Anki states.
- `test_e2e.py ADDON_DIR` (needs `pip install anki` and node): real Anki backend
  scheduling states → script → Anki's answer path; rebuild, reschedule, clear, uninstall.
