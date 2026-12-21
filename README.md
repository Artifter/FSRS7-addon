# FSRS-7 Sync (Anki add-on)

Schedules reviews with **FSRS-7** in stock Anki (23.10+), and makes every synced
device that runs Anki's custom scheduling (other desktops, AnkiDroid, AnkiMobile)
use it too. Only the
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
card states. **Resume** brings the states of cards answered meanwhile up to date
from the review log (see [Keeping states up to date](#keeping-states-up-to-date)).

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

## Keeping states up to date
A card's FSRS-7 state is derived from its review history, so the add-on keeps
the two in step on its own. Only its customData keys are written, with no undo
entry:
- **Wiped states** (customData cleared by another tool, e.g. FSRS Helper's
  *Clear custom data*): rebuilt from the review log the next time you return
  to the deck list (checked in the background, at most once a minute).
- **Answers the script didn't see** (FSRS-7 was paused, or the card was answered
  on a client that doesn't run custom scheduling): at startup and after every
  sync, these cards get their state recomputed from the review log. Until then,
  the scheduler script notices a state that predates the card's last answer
  (with FSRS on in Deck Options) and starts from Anki's memory state instead,
  which saw that answer.
- **Edited history** (e.g. FSRS Helper's *Remedy Hard misuse* or *Clear manual
  rescheduling*): every state is recomputed from the edited log. New answers
  and reviews arriving by sync are not mistaken for edits.

**These writes never override answers from other devices.** When a card was
changed on two devices between syncs, Anki keeps the copy with the newer
modification time and discards the other copy's card changes. A normal save
stamps "now", so a background recompute on the desktop could undo the effect of
an answer given on a phone that hadn't synced yet. The add-on instead moves a
card's modification time just one second past its previous value: newer than
the server's copy, so the state still syncs, but older than any answer or edit
made elsewhere since, which therefore wins. That card then gets its state at the
next upkeep. `tests/test_sync_conflict.py` checks this with Anki's own sync
server, in both sync orders. Like any change without an undo step, these writes
clear Anki's undo history.

Limits of the automatic checks: an answer given elsewhere within an hour of
the stored state isn't detected as missed. The scheduler script's own check only
covers review cards with FSRS on in Deck Options. Neither matters once the
desktop has synced and run its upkeep.

**Rebuild** and **Remove** are different. You start them, and each is one Edit ›
Undo step, so they save normally. Sync your other devices before running them,
as with any bulk change in Anki.

## Using it with FSRS Helper
[FSRS Helper](https://github.com/open-spaced-repetition/fsrs4anki-helper) works
from Anki's own FSRS-6 memory state. Unchanged, its **Reschedule** (including
*auto reschedule after sync* and *Easy Days*) and **Disperse siblings** would
replace FSRS-7 intervals with FSRS-6 ones. While FSRS-7 is on, this add-on
hands those two features FSRS-7's interval for each card. Helper still applies
its own fuzz, load balancing, easy days and maximum interval, and writes its own
`v` customData key, which is kept. When FSRS-7 is paused, Helper behaves exactly
as without this add-on.

- Install FSRS-7 Sync on **every desktop that has FSRS Helper**. Helper's
  rescheduling runs on the computer it's installed on. Without FSRS-7 Sync next
  to it, Helper's automatic rescheduling after sync on that computer would put
  cards back on FSRS-6 intervals.
- The connection relies on Helper's internal functions. The add-on checks that
  they still look exactly as expected before connecting, and otherwise leaves
  Helper untouched (see the last point).
- *Postpone*, *Advance*, *Flatten* and *Schedule break* move due dates on
  purpose, like Anki's *Set due date*. FSRS-7 still times the next review from
  the real last answer, so they need no change.
- Helper's statistics and its memory-state display show Anki's FSRS-6 values.
  For FSRS-7 values use **FSRS-7 card info** and the browser columns.
- If an FSRS Helper version's code isn't recognised, the add-on says so once at
  startup. Its Reschedule and Disperse would then use FSRS-6 intervals, so avoid
  them and turn off its automatic rescheduling.

## Notes
- If the custom scheduling field also holds other code that sets intervals (for
  example the old FSRS4Anki scheduler), the add-on warns once. That code runs
  after FSRS-7 on every device and would override it.
- The optimizer follows fsrs-rs's FSRS-7 training step by step: every review
  after a card's first is an item (same-day ones included, no outlier filter),
  FSRS-7's recency weights `0.0667 + 0.9333·(i/n)^11.25`, no pre-training,
  9 epochs over batches of whole cards (up to 512 predictions), summed weighted
  log loss plus the L2 pull toward the defaults, Adam with a cosine-annealed
  learning rate from 0.0118, fsrs-rs's parameter bounds, exact gradients.
  Schedule penalties are off, as in the Anki fork. New parameters are kept only
  if they beat the current ones. It runs in pure Python (Anki ships no numpy):
  about 0.4 ms per review per epoch, so 100k reviews take roughly 6 minutes.
  `optimizerEpochs` in Settings trades accuracy for speed.
- Review history is read with the same rules as Anki's FSRS (resets, cramming,
  set-due-date entries, incomplete histories).
- `fsrs7_core.js` / `fsrs7.py` are 1:1 ports of fsrs-rs `src/model_v7.rs`
  (rev 9fb03928, the revision JSchoreels/anki pins).

## Tests
- `python tests/test_math.py .`: ports vs fsrs-rs reference values, dual-number
  gradients vs finite differences, optimizer on synthetic data.
- `python tests/test_history.py .`: review-log rules match Anki's.
- `python tests/test_real_anki.py .` (needs `pip install aqt pyqt6
  pyqt6-webengine`): starts the real Anki desktop app offscreen with a throwaway
  profile and answers cards in Anki's own reviewer, whose web view runs the
  scheduling script. States, intervals and learning delays are checked
  against the Python FSRS-7.
- `python tests/test_sync_conflict.py .`: a desktop and a phone syncing through
  Anki's own sync server. The add-on's automatic writes never override an
  answer the phone hadn't synced yet, in either sync order.
- `python tests/replay_check.py . DATA...` (needs `pip install pyarrow` for
  parquet): replays real or synthetic review logs (anki-revlogs-10k layout) card
  by card through Anki and the scheduler script, in six setups. Every decision
  is checked against an independent Python FSRS-7.
- `node tests/test_script.js .`: scheduler script with mocked Anki states.
- `python tests/test_e2e.py .` (needs `pip install anki` and node): the real Anki
  backend, with FSRS on and off. Every answer keeps Anki's own memory state. The
  rebuild and reschedule can be undone. Removal restores the user's script byte
  for byte and leaves the review log, notes and untouched cards identical. FSRS-6
  rescheduling through Deck Options works afterwards. Version-1 repair works.
- `QT_QPA_PLATFORM=offscreen python tests/test_ui.py .` (needs `pip install aqt
  pyqt6 pyqt6-webengine`): menus, hooks, dialogs, the delete/disable prompts,
  card info, browser columns and the automatic upkeep with real Qt.
- `QT_QPA_PLATFORM=offscreen python tests/test_helper_compat.py . HELPER_DIR`
  (HELPER_DIR: a checkout of fsrs4anki-helper with its submodule): FSRS Helper's
  own Reschedule, auto reschedule after sync, Disperse siblings, Clear custom
  data and Remedy SQL on a collection with months of history, with FSRS-7 on and
  paused.
