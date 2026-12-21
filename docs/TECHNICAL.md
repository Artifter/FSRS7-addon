# Technical details

## What is stored
| What | Where |
|---|---|
| The scheduler | a marked block at the top of the custom scheduling script (Deck Options › Advanced); your own code stays below it, unchanged |
| Settings and parameters | config key `fsrs7SyncConfig` |
| Each card's FSRS-7 state | customData keys `s7` (slow stability), `f7` (fast stability), `d7` (difficulty), `t7` (last answer) |

All of it syncs. The add-on never edits the review log, notes, deck options or
Anki's memory state. Answers go through Anki's normal path; FSRS-7 only picks the
interval. The optional reschedule in Rebuild uses Anki's **Set due date**, which is
logged, and skips suspended, buried and filtered-deck cards.

If the add-on's folder was deleted without **Remove**, delete the text between
`BEGIN FSRS7-SYNC` and `END FSRS7-SYNC` from the custom scheduling field and sync.
Leftover customData keys are harmless.

When going back to FSRS-6, Anki only reschedules on Save if something changed. If
Optimize keeps the same parameters, change the desired retention, save, and change
it back.

If the field also holds other code that sets intervals (such as the old FSRS4Anki
scheduler), that code runs last and overrides FSRS-7. The add-on warns about this.

## The model
Predicted recall is a weighted average of two forgetting curves, one for the fast
and one for the slow stability. The weights depend on the card's state, so new cards
follow the steep curve and mature ones the flat curve. Every answer updates both
stabilities and the difficulty. See the
[FSRS wiki](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm)
for the formulas. `fsrs7.py` and `fsrs7_core.js` are ports of fsrs-rs's `model_v7.rs`.

## Settings
| Setting | Default | |
|---|---|---|
| `retention` | 0.9 | desired retention |
| `maxInterval` | 36500 | whole days |
| `fuzz` | true | spread review intervals of 2.5 days or more |
| `fsrsLearningSteps` | true | `false` keeps the learning and relearning steps from Deck Options |
| `minLearningSecs` | 60 | shortest learning delay |
| `decks` | `[]` | per-deck values, e.g. `{"deck": "Japanese", "retention": 0.85}`; subdecks inherit them, and a deck can have its own `params` |
| `onlyListedDecks` | false | use FSRS-7 only for the decks listed in `decks` |
| `optimizerEpochs` | 9 | most passes over the data |
| `optimizerMaxReviews` | 1000000 | above this, a random sample of cards is used |
| `optimizerSchedulingPenalties` | true | avoid tiny same-day intervals and sudden interval jumps |

## Learning and review
Intervals under a day keep a card in learning; from one day on it is a review card,
in whole days. Both a 23-hour delay and a 1-day interval come due when Anki's next
day starts, so due times don't jump at the switch. Again counts as a lapse only on
review cards. Anki's built-in FSRS switches at half a day.

## Keeping states in step
States are derived from the review log. The add-on recomputes them when they are
missing, when a card was answered without the script (for example while paused), and
when the log was edited. It checks at startup, after each sync, and when you return
to the deck list.

When two devices changed the same card, Anki keeps the copy with the newer
modification time. These automatic writes therefore only move that time one second
past its previous value, so an answer from a device that hasn't synced yet always
wins. **Rebuild** and **Remove** save normally and can be undone, so sync your other
devices before using them.

## FSRS Helper
Helper's Reschedule, Easy Days and Disperse siblings get FSRS-7's interval, and
Helper then applies its own fuzz, balancing and limits. The add-on only connects if
Helper's code looks as expected. Otherwise it leaves Helper alone and warns once.

## Optimizer
A pure Python port of fsrs-rs's FSRS-7 training with its settings of 13 December
2026: all reviews including same-day ones, recency weights, batches of 192, at most
400 steps, NAdam. With the same batches it gives fsrs-rs's parameters to 4 decimals.
100,000 reviews take about 2 seconds. If the new parameters don't predict your
reviews better than the current ones, it asks before using them.

## Upgrading from version 1
Version 1 stored FSRS-7 values in Anki's own memory state. On first start, the
add-on offers to restore the values Anki computes from your review history.

## Tests
Most need `pip install anki` and node;
the last three also need `aqt pyqt6 pyqt6-webengine` and
`QT_QPA_PLATFORM=offscreen`.

```
python tests/test_math.py .            # model and optimizer against fsrs-rs
python tests/test_history.py .         # review-log rules
node   tests/test_script.js .          # the scheduler script on its own
python tests/test_e2e.py .             # real Anki backend, install to removal
python tests/test_sync_conflict.py .   # two devices and Anki's sync server
python tests/replay_check.py . DATA    # replay review logs, check every decision
python tests/test_ui.py .              # menus, dialogs, automatic upkeep
python tests/test_real_anki.py .       # the real Anki app and its reviewer
python tests/test_helper_compat.py . HELPER_DIR   # FSRS Helper's own code
```
