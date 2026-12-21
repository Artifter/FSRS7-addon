# FSRS-7 Sync (Anki add-on)

Schedules reviews with **FSRS-7** in stock Anki (23.10+), and makes every synced
device (other desktops, AnkiDroid, AnkiMobile, AnkiWeb) use it too. Only the
desktop where you change settings needs the add-on. Everything it does can be
taken out again without losing or changing any of your data (see
[Removing the add-on](#removing-the-add-on--going-back-to-fsrs-6)).

## Setup
1. Build it with `./build.sh` and install `fsrs7_sync.ankiaddon` (double-click it,
   or Tools › Add-ons › Install from file).
2. Tools › FSRS-7 Sync › **Optimize parameters…** fits the 34 FSRS-7 parameters to
   your review history (or keep the fsrs-rs defaults).
3. Tools › FSRS-7 Sync › **Rebuild memory states from history…** Tick *Also move
   review cards to their FSRS-7 due dates* to put existing cards on FSRS-7
   intervals right away.
4. **Sync.** Other devices pick everything up on their next sync.

Settings (Tools › FSRS-7 Sync › Settings…): desired retention, maximum interval,
fuzz, FSRS-7 learning steps on/off, minimum learning delay, and per-deck
overrides (`{"deck": "Japanese", "retention": 0.85, "params": [...]}`; subdecks
inherit them). The optimizer can fit any deck override separately.

## What it writes, and what it never touches
The add-on puts exactly three things into your collection:

| What | Where | Synced |
|---|---|---|
| The FSRS-7 scheduler | its own marked block at the top of the custom scheduling script (Deck Options › Advanced); your own code there stays below it, unchanged | yes |
| Settings and parameters | config key `fsrs7SyncConfig` | yes |
| Each card's FSRS-7 state | four customData keys: `s7` slow stability, `f7` fast stability, `d7` difficulty, `t7` last answer time; other customData keys are left alone | yes |

It never edits the review log, notes, deck options, or Anki's own memory state.
Answers go through Anki's normal answer path: FSRS-7 only picks the interval or
learning delay. So the review log holds exactly what Anki writes for those
answers, and Anki keeps updating its own FSRS-6 memory state in the background
(when FSRS is on in Deck Options) or keeps SM-2 data (when it is off). The
optional reschedule in the rebuild uses Anki's own **Set due date**, which is
logged in the review history like any manual change and leaves suspended,
buried and filtered-deck cards alone. Rebuild and removal are each one
Edit › Undo step.

FSRS-7 values are shown by the add-on itself: right-click a card in the reviewer
or browser › **FSRS-7 card info**, and the browser columns *FSRS-7 Stability /
Difficulty / Retrievability*. Anki's own Card Info keeps showing Anki's values.

## Removing the add-on / going back to FSRS-6
1. Tools › FSRS-7 Sync › **Remove FSRS-7 from collection…** This deletes the
   scheduler block (your own scheduling code stays byte for byte) and the four
   customData keys, and switches the settings off. Your parameters stay saved
   unless you tick the delete option. It can be undone.
   If you delete the add-on from Tools › Add-ons, it offers this step first.
   If you disable it, it offers to pause FSRS-7, because the scheduler lives in
   your collection and would otherwise keep running on every device.
2. **Sync**, so your other devices stop using FSRS-7.
3. Deck Options › FSRS: **Optimize**, tick **Reschedule cards on change**, **Save**.
   Anki recomputes memory states from your review history and reschedules.
   Note that Anki only reschedules on Save when something changed (parameters,
   desired retention, or FSRS switched on). If Optimize keeps the same
   parameters, change the desired retention, save, and change it back.

If you delete the add-on's folder by hand instead, remove the block between
`BEGIN FSRS7-SYNC` and `END FSRS7-SYNC` in Deck Options › Advanced › Custom
scheduling, and sync. The leftover customData keys are harmless.

**Pause** (Tools › FSRS-7 Sync › Pause) stops FSRS-7 everywhere but keeps the
card states. **Resume** offers to rebuild them from the reviews done meanwhile.

### Upgrading from version 1
Version 1 wrote FSRS-7 values into Anki's own memory state, and Anki copies
that difficulty into the review log's ease column for each answer. On first
start, this version offers **Restore Anki memory states**. It sets every card
the add-on touched back to the memory state Anki itself computes from your
review history (or clears it when FSRS is off, as Anki does). Review-log rows
written by version 1 are not modified: the add-on never edits the review log.
Those rows only affect Anki's starting estimate for cards whose history is
incomplete (imported or partly deleted). For such cards, Anki rescheduling with
FSRS-6 still recomputes everything from the ratings and dates.

## Learning and relearning steps
Two modes, set with `fsrsLearningSteps` in the settings:

**FSRS-7 steps (default, `true`).** The step lists in Deck Options are ignored.
On every answer to a new, learning or relearning card, and on Again for a review
card, FSRS-7 works out when recall drops to your desired retention:
- under a day: the card stays in (or goes to) learning/relearning, due after
  that delay (at least `minLearningSecs`, default 60 s). Anki adds its usual
  small random jitter;
- a day or more: the card becomes a review card with that interval (fuzzed).

So the delays follow your answers and the time that actually passed. With the
default parameters, Again on a new card comes back after about a minute, Good a
minute later after about half an hour, then a few hours, then the card
graduates. Good on a new card usually graduates straight away (about 4 days).
A lapse on a well-known card may go straight back to review if FSRS-7 expects
it to last a day or more. Hard/Good/Easy on review cards always stay in review.

**Anki's steps (`false`).** Anki's learning and relearning steps from Deck
Options apply unchanged. FSRS-7 sets the interval when a card graduates from
learning or relearning, and every review interval.

In both modes every answer, same-day ones included, updates the card's FSRS-7
state with the exact time since the previous answer. Lapses, leeches and ease
stay Anki's own, and filtered decks that don't reschedule keep Anki's preview
behaviour.

## Notes
- The optimizer follows fsrs-rs's FSRS-7 training: recency-weighted log loss over
  all reviews (same-day included), L2 pull toward the defaults, Adam, fsrs-rs's
  parameter bounds, exact gradients. New parameters are kept only if they beat
  the current ones. It runs in pure Python (Anki ships no numpy): about 0.4 ms
  per review per epoch, so 100k reviews × 5 epochs takes roughly 3–4 minutes.
  fsrs-rs's optional scheduling penalties are not included.
- Review history is read with the same rules as Anki's FSRS (resets, cramming,
  set-due-date entries, incomplete histories).
- `fsrs7_core.js` / `fsrs7.py` are 1:1 ports of fsrs-rs `src/model_v7.rs`
  (rev 9fb03928, the revision JSchoreels/anki pins).

## Tests
- `python tests/test_math.py .`: ports vs fsrs-rs reference values, dual-number
  gradients vs finite differences, optimizer on synthetic data.
- `python tests/test_history.py .`: review-log rules match Anki's.
- `node tests/test_script.js .`: scheduler script with mocked Anki states.
- `python tests/test_e2e.py .` (needs `pip install anki` and node): the real Anki
  backend, with FSRS on and off. Every answer keeps Anki's own memory state. The
  rebuild and reschedule can be undone. Removal restores the user's script byte
  for byte and leaves the review log, notes and untouched cards identical. FSRS-6
  rescheduling through Deck Options works afterwards. Version-1 repair works.
- `QT_QPA_PLATFORM=offscreen python tests/test_ui.py .` (needs `pip install aqt
  pyqt6 pyqt6-webengine`): menus, hooks, dialogs, the delete/disable prompts,
  card info and browser columns with real Qt.
