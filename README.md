# FSRS-7 Sync (Anki add-on)

Schedules reviews with **FSRS-7** in stock Anki (23.10+), and makes every synced
device that runs Anki's custom scheduling (other desktops, AnkiDroid, AnkiMobile)
use it too. Only the
desktop where you change settings needs the add-on. Everything it does can be
taken out again without losing or changing any of your data (see
[Removing the add-on](#removing-the-add-on--going-back-to-fsrs-6)).

## Why FSRS-7
FSRS predicts how likely you are to remember a card at any moment, and shows it
when that chance falls to your desired retention. Every version up to FSRS-6
counts time in **whole days**. FSRS-7 is the first to work with exact time, so one
model covers everything from a minute to years. That matters most where memory
changes fastest: on the day you learn or relearn a card.

| | FSRS-6 | FSRS-7 |
|---|---|---|
| Time between reviews | whole days | exact, down to seconds |
| Recall later the same day | treated as 100% | falls from the first minute |
| Same-day answers | same effect after 1 minute or 8 hours | effect depends on the actual gap |
| When to see a card again today | fixed steps you choose (`1m 10m`) | worked out from your memory of that card |
| Memory of a card | one stability | a fast and a slow stability |
| Forgetting curve | one shape per user (1 parameter) | shape changes with each card's state (11 parameters) |
| Parameters | 21 | 34 |

In the [srs-benchmark](https://github.com/open-spaced-repetition/srs-benchmark)
(about 10,000 Anki users, predicting reviews the model hasn't seen), FSRS-7 is
more accurate. Lower log loss and RMSE are better, higher AUC is better:

| Reviews predicted | Model | Log loss | RMSE (bins) | AUC |
|---|---|---|---|---|
| **All, same-day included** (519 million) | FSRS-6 | 0.3842 | 0.0985 | 0.6830 |
| | FSRS-7 with recency weights and schedule penalties | **0.3188** | **0.0586** | **0.7506** |
| **Next day or later** (350 million) | FSRS-6 as Anki trains it | 0.3443 | 0.0635 | 0.7074 |
| | FSRS-7 with recency weights | **0.3370** | **0.0593** | **0.7220** |

So long intervals get somewhat better, and same-day predictions get much better.
FSRS-6 was never meant to predict same-day recall: there it does no better than
always guessing your average (log loss 0.3816). FSRS-7's default parameters are
already good, but the figures above are for parameters fitted to each user, so run
**Optimize parameters**. (Figures from the benchmark's README, November 2026. This
add-on uses the same model with fsrs-rs's newer, shorter training from December;
its authors measured nearly the same accuracy: mean log loss 0.3013 instead of
0.3016 on 100 collections, slightly worse on the very largest.)

### How it models same-day reviews
A card has two memory strengths instead of one:

- a **fast** one that jumps up with every success but whose memory drops steeply
  within minutes to hours;
- a **slow** one that builds up gradually and fades over days to years.

Each has its own forgetting curve, and the predicted recall is a weighted average:

```
recall(t) = (W_fast · R_fast(t) + W_slow · R_slow(t)) / (W_fast + W_slow)
```

`t` is the exact time since your last answer, as a fraction of a day. By default
`W_slow` grows as the slow memory gets stronger. A new card therefore follows the
steep early drop, while a well-known card is almost pure long-term memory. This
gives the typical shape of real forgetting, a fast drop and then a long flat
tail, which is hard to fit with a single curve.

Every answer updates both strengths, however soon it comes, and the update depends
on how likely you were to remember at that moment. Recalling something you had
almost forgotten strengthens it more than repeating it straight away. With the
default parameters, for a new card answered **Again** and then **Good**:

| Good comes after | Chance you'd remember | Next review (90% retention) |
|---|---|---|
| 1 minute | 78% | 27 minutes |
| 10 minutes | 71% | 1.2 hours |
| 1 hour | 66% | 2 hours |
| 12 hours | 56% | 4 hours |

FSRS-6 treats all four rows the same.

### How it models learning a card for the first time
There is no history yet, so the first answer picks the starting strengths. There
is one learned value per button (the first four parameters), with the fast strength
starting at 80% of the slow one, plus a starting difficulty. FSRS-6 fits these
values in a separate step before the rest; FSRS-7 fits them together with all other
parameters, same-day reviews included. With the default parameters:

| First answer | Recall after 10 min | 4 hours | 1 day | 3 days | 90% is reached after |
|---|---|---|---|---|---|
| Again | 71% | 60% | 52% | 48% | a few seconds |
| Hard | 95% | 92% | 89% | 85% | 14 hours |
| Good | 97% | 95% | 94% | 91% | 4.8 days |
| Easy | 99% | 98% | 98% | 97% | 54 days |

From there the same formulas run on every further answer, so there is no separate
"learning mode". This add-on uses that directly: while the next interval is under
a day the card stays in learning, and once it reaches a day the card graduates.
A new card you fail and then get right each time comes back after about

> Again → 1 min → 27 min → 4 h → 1 day → 4 days

You don't choose these steps. They follow from your parameters, your desired
retention and the time that really passed. If you come back after three hours
instead of 27 minutes, the next step takes that into account. See
[Learning and relearning steps](#learning-and-relearning-steps) for the details
and for how to keep Anki's own steps.

The formulas are in the
[FSRS wiki](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm);
`fsrs7.py` is a readable implementation.

## Setup
1. Build it with `./build.sh` and install `fsrs7_sync.ankiaddon` (double-click it,
   or Tools › Add-ons › Install from file).
2. Tools › FSRS-7 Sync › **Optimize parameters…** fits the 34 FSRS-7 parameters to
   your review history (or keep the fsrs-rs defaults).
3. Tools › FSRS-7 Sync › **Rebuild memory states from history…** Tick *Also move
   review cards to their FSRS-7 due dates* to put existing cards on FSRS-7
   intervals right away.
4. **Sync.** Other devices pick everything up on their next sync.

**Set your desired retention and maximum interval in the add-on, not in Deck
Options.** Anki's own values don't apply to answers scheduled by FSRS-7 (see
[Deck Options: what still applies](#deck-options-what-still-applies)). The
defaults are 90% and 36,500 days (100 years).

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

## Deck Options: what still applies
FSRS-7 decides when a card comes back, so the options that would shape that
interval have no effect on your answers while it is on:

| Deck Options setting | With FSRS-7 on | Use instead (add-on settings) |
|---|---|---|
| Desired retention | **ignored** | `retention`, also per deck |
| Maximum interval | **ignored** | `maxInterval` (whole days, for all decks) |
| FSRS parameters | ignored | `params`, set by *Optimize parameters…* |
| Learning steps, relearning steps | ignored, unless `fsrsLearningSteps` is `false` | `minLearningSecs` for the shortest delay |
| Graduating, easy and minimum interval | ignored | none |
| Starting ease, easy bonus, hard/new interval, interval modifier | ignored | none |
| Easy Days, load balancer | ignored | none in this add-on ([FSRS Helper](#using-it-with-fsrs-helper) has its own) |
| New cards/day, reviews/day, card order, burying | apply as usual | |
| Leech threshold and action, timers, audio | apply as usual | |

This holds for every deck and preset. To leave some decks to Anki entirely, list
the ones you want on FSRS-7 under `decks` and set `onlyListedDecks` to `true`.

**Avoid "Reschedule cards on change"** in Deck Options while FSRS-7 is on. That is
Anki's own FSRS-6 rescheduling, and it moves your cards to FSRS-6 due dates. If it
happens, run *Rebuild memory states from history…* with the due-date box ticked.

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
  small random jitter. A delay that runs past Anki's next day start (4 am by
  default) becomes "the next day", as with any learning step;
- a day or more: the card becomes a review card. Anki stores review intervals in
  whole days, so 25 and 35 hours both become 1 day; from 2.5 days they are fuzzed.

The switch at one day doesn't make due times jump: a 23-hour delay and a 1-day
interval both come due when Anki's next day starts. What changes is how Anki
counts the card. Again on a review card is a lapse and can make it a leech; Again
on a learning card isn't. Anki's built-in FSRS switches at half a day instead. That
would hold a 14-hour delay back until the next morning even when it fits into the
same day, so this add-on keeps one day.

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
- The optimizer follows fsrs-rs's current FSRS-7 training step by step (settings of
  13 December 2026; the Anki fork still pins the November version): every review
  after a card's first is an item (same-day ones included, no outlier filter),
  recency weights `0.0667 + 0.9333·(i/n)^11.25`, no pre-training, batches of whole
  cards (up to 192 predictions), at most 400 steps or 9 passes, NAdam with a
  cosine-annealed learning rate from 0.024, a decoupled pull toward the defaults,
  fsrs-rs's parameter bounds. With identical batches it reproduces fsrs-rs's
  parameters to 4 decimals. If the new parameters don't predict your reviews better
  than the current ones, it asks before using them.
- `optimizerSchedulingPenalties` (on by default, as in the Anki fork) steers the
  optimizer away from parameters that give very short same-day intervals at high
  retention, or sudden huge jumps between intervals. It costs a little accuracy.
- The optimizer is pure Python, because Anki ships no numpy, but it computes all 34
  derivatives in one backward pass. 100,000 reviews take about 2 seconds, a million
  about 20. Above `optimizerMaxReviews` (1,000,000 by default) it uses a random
  sample of cards.
- Review history is read with the same rules as Anki's FSRS (resets, cramming,
  set-due-date entries, incomplete histories).
- `fsrs7_core.js` / `fsrs7.py` are 1:1 ports of fsrs-rs `src/model_v7.rs`
  (rev 9fb03928, the revision JSchoreels/anki pins).

## Tests
- `python tests/test_math.py .`: ports vs fsrs-rs reference values; the optimizer's
  gradient vs independently computed derivatives; schedule penalties vs
  srs-benchmark's reference values; whole training runs vs parameters trained by the
  real fsrs-rs (`fsrs_rs_golden.json`); optimizer on synthetic data.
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

## Licence and credits
Copyright (C) 2026 Artifter. This add-on is free software under the
[GNU Affero General Public License](LICENSE), version 3 or (at your option) any
later version, the same licence as Anki. It comes without any warranty.

FSRS-7 and its reference implementation are by
[Open Spaced Repetition](https://github.com/open-spaced-repetition). The maths and
the optimizer are ports of [fsrs-rs](https://github.com/open-spaced-repetition/fsrs-rs)
(BSD 3-Clause, see `THIRD-PARTY.txt`).
