# Technical details

## What is stored
| What | Where |
|---|---|
| The scheduler | a marked block at the top of the custom scheduling script (Deck Options › Advanced); your own code stays below it, unchanged |
| Settings and parameters | config key `fsrs7SyncConfig` |
| Each card's FSRS-7 state | customData keys `s7` (slow stability), `f7` (fast stability), `d7` (difficulty), `t7` (last answer), `i7` (the interval FSRS-7 gave the card, 0 for a learning delay) |

All of it syncs. The add-on never edits the review log, notes, deck options or
Anki's memory state. Answers go through Anki's normal path; FSRS-7 only picks the
interval.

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
for the formulas. `fsrs7.py` and `fsrs7_core.js` are ports of fsrs-rs's `model_v7.rs`; the
tests compare both with values from it.

## Settings
Saved in the collection, so they sync. **Schedule with FSRS-7** off does the same as
**Switch FSRS-7 off for now** in the menu.

- **The label on cards:** the script adds **FSRS-7 ✓** to the reviewer's page after it has
  set the intervals, so it only appears where the script ran for that card. If the script
  fails, it says **FSRS-7 ✗** and Anki's own interval is used. The label is outside the
  card's text, ignores clicks and isn't read out. If it can't be drawn, nothing else changes.
  The numbers under it (off by default) are the card's values before the answer, the same
  as in **FSRS-7 card info**: difficulty (D), and the time until the long-term (L) and the
  short-term memory (S) alone would fall to 90% recall. The stability of the whole card
  lies between the two. The stored `s7` and `f7` can't be compared directly, as they mark
  different points of their curves (about 95% and 24% with the default parameters).
  The ✓ is green if FSRS-7 also chose the date the card has now, by an answer, by **Move my
  cards**, or through FSRS Helper's Reschedule and Disperse siblings. The state can't show that, because every card
  gets one from the review log. So `i7` holds the interval FSRS-7 chose, and the ✓ is green as
  long as the card still has it: whatever else gives a card another date changes its interval
  too. (Only *Set due date* with FSRS off in Deck Options doesn't; **Check my cards** sees that in the log.)
  If customData is full, `i7` is left out and the ✓ stays grey.
  For cards from before `i7` existed, the add-on fills it in once where it can tell: `t7` is a
  little before the answer if the script scheduled it, and a moved card has an interval within
  FSRS-7's range that isn't in the log. Cards whose state was recalculated since can't be told
  apart and stay grey until their next answer.
- **Decks:** a rule covers its subdecks, and the closest rule wins. Values left at
  "Same as all" follow the General tab. Rules remember the deck's id and follow
  renames; a deck renamed on a phone is updated when a computer with the add-on
  syncs, which then syncs once more to tell the phone.
- **Own parameters:** list the deck, then pick it in *Adapt FSRS-7 to my memory* or in
  the Optimizer tab.
- **"Ignore cards reviewed before"** in Deck Options is respected, for training and
  for card states. So is **"Historical retention"**, for cards whose first answers are missing.
- **Shortest learning delay** (60 s) only matters while FSRS-7 chooses the learning
  delays. With that off, the learning and relearning steps in Deck Options apply.

## Retention that rises with stability
Off by default (`risingRetention`, for all decks). A card then waits until its chance of recall falls to
`desired retention + 0.03 × log10(s7 / 50)` instead of the same number for every card, with `s7` after the
answer. It isn't pushed below 60% or above 97%. With 85%, that is about 80% for a card with `s7` = 1, 85% at 50
and 88% at 500. A deck's own retention is shifted the same way.

The reason: high recall of young cards costs many reviews that soon don't matter, while a few points
more on mature cards cost few. This assumes that FSRS-7 describes memory correctly and hasn't been measured
with real use, so the option is experimental.

States don't depend on it. Cards keep their dates until they are answered or moved. *Check my cards* shows the
average target of the due cards.

## Learning and review
Intervals under a day keep a card in learning; from one day on it is a review card,
in whole days. Both a 23-hour delay and a 1-day interval come due when Anki's next
day starts, so due times don't jump at the switch. Again counts as a lapse only on
review cards. Anki's built-in FSRS switches at half a day. In a filtered deck, cards
that come back within a day stay, and the others go back to their own deck, as in Anki.

With some parameters the FSRS-7 formulas give a better answer a shorter interval. As
Anki does for days, the script never lets a better answer bring the card back sooner.

## Keeping states in step
States are derived from the review log and the parameters. The add-on compares them
with the log and replaces wrong ones: at startup, after each sync, after a change of
settings and when you return to the deck list. It looks at cards that have no state,
whose history was edited, that were answered or came in by sync since the last look, or
that use other parameters now (changed in Settings or on another computer, or the card
moved to another deck, or "Historical retention" or the date to ignore reviews before
changed). For that it keeps a small file in `user_files` on that computer.
Undoing an answer needs no correction: Anki puts the card's earlier state back, and your
undo history stays.

The log of some cards doesn't start with learning: a new card that got a date by hand, or one
learned before the date in "Ignore cards reviewed before". The state FSRS-7 calculated at the
last answer then knows more than the log, so it stays. It is calculated from the log only if
the parameters or the history changed, or if two devices answered the card before they synced.

The script doesn't run for Anki's *Grade Now*, and a card that got a date after *Forget*
still has its old state. The add-on corrects these right away, in the same undo step.

Anki only reads the script when the review screen opens. When the script changes, the add-on
has Anki refresh that screen: at once after a change you make, otherwise when you return to
its window. An answer never refreshes it, as Anki shows the next card itself.

When two devices changed the same card, Anki keeps the copy with the newer
modification time. These automatic writes therefore only move that time one second
past its previous value, so an answer from a device that hasn't synced yet always
wins. **Move my cards**, **Repair** and **Remove** save normally and can be
undone, so sync your other devices before using them.

A phone has only the script, so it can meet a card whose last answer was given where
the script doesn't run (an app without custom scheduling). The script compares `t7` with the time of the
last answer as Anki sees it and, if `t7` is more than two days older, starts from
Anki's memory state instead (with own steps of several days, where Hard waits longer than
the step, a little later). A missed answer less than two days after the stored one
goes unnoticed until a computer with the add-on syncs.

## Load balancing
The same rules as Anki's load balancer (`load_balancer.rs`), for FSRS-7's intervals: among
the days near the interval, a day gets the weight (1 / cards due)^2.15 × (1 / interval)^3,
and 1 if it is empty. Cards are counted for each preset. *Easy Days* count, and with *Bury
review siblings* on, cards of one note keep apart. Intervals over 90 days aren't balanced.

Anki's balancer can't be called from outside, and a scheduling script can't see how many
cards are due. So just before Anki runs the script, the add-on counts them and puts the numbers into
the reviewer's page (`window.fsrs7Load`, made by `balance.py`). They carry the card's seed, and the script
ignores numbers for another card. Nothing of this is saved or synced. Where the add-on
doesn't run (phones), the script picks a day at random, as it did before.

It follows Anki's own switch for its load balancer (on by default) and the add-on's
**Spread out due dates**. Two differences: only cards that come back on a day are
counted, while Anki also counts new cards whose position looks like a day, and cards
in filtered decks count for their home deck.

When all cards are moved at once, each gets its day in turn, with the cards that stay
and those already placed counted (up to a year ahead, and today's work includes overdue and answered cards, as
in Anki's `rescheduler.rs`). Moving the same cards again changes nothing.

## Moving cards to FSRS-7 dates (reschedule)
Every review card gets the interval FSRS-7 would have chosen at its last answer, and
is due that many days after it, as with FSRS Helper or Anki's *Reschedule cards on
change*. If that day has passed, the card is overdue by exactly that much. Intervals
are spread out a little unless you switched that off (see *Load balancing*). New, learning and suspended
cards keep their dates. Only the interval and due date change; nothing is added to
the review log, and it is one undo step. Dates set with *Set due date* are kept if you
tick that option. A chosen deck includes its subdecks, and other decks aren't touched.

The window calculates every card's new date before anything is written, with the same
function that then moves them, so the numbers it shows are exact. Daily limits in Deck
Options aren't taken into account.

## Settings and sync
Anki doesn't merge settings. The collection that was changed last replaces all
settings on the other side, including the FSRS-7 script. A phone used before it has
synced can therefore bring older settings back, or FSRS-7 itself after it was switched off or removed.

- **Noticing it:** every change gets an id, and the settings list the changes they are
  built on. Each computer keeps a copy in `user_files`. If a sync brings settings its
  copy is built on, they are older: the add-on restores the copy and offers to sync
  again. If two computers made separate changes, it asks once which to keep. The second sync
  waits until Anki has finished with media files, because until then Anki doesn't start one.
- **Not causing it:** changes the add-on makes on its own (a new script after an update,
  card repairs) wait for the first successful sync after Anki starts. Without a sync
  account, or once you have studied anyway, they don't wait.

A backup or another collection file that takes the place of your collection isn't a sync: its
settings are used as they are.

Only a computer with the add-on can do this. If FSRS-7 comes back after you deleted the
add-on, remove its block from the custom scheduling field as described above.

Settings that can't be right (a damaged collection) are replaced by the computer's own
copy, or by standard values without one, and the add-on says so. The script checks its
parameters too and leaves the card to Anki if they are damaged.

## Several computers
The synced script carries a version number. A computer with an older add-on doesn't
replace a newer script: it asks you to update, and until then only switching
FSRS-7 off and removing it work there. If you delete the add-on, it says when another
profile on that computer still uses it, because each profile has its own collection. Versions before 21 December 2026 don't know about this, so update every
computer once.

## FSRS Helper
Helper's Reschedule, Easy Days and Disperse siblings get FSRS-7's interval, and
Helper then applies its own fuzz, balancing and limits. Its option `reschedule_threshold`
compares with Anki's own FSRS, so it doesn't count for these cards. The add-on only connects if
Helper's code looks as expected. Otherwise it leaves Helper alone and warns once.
While FSRS-7 is off or was never switched on, Helper works as if the add-on weren't there.
Most of Helper's functions need FSRS to be on in Deck Options; that is Helper's own rule.

## Optimizer
A pure Python port of fsrs-rs's FSRS-7 training with its settings of 13 December
2026: all reviews including same-day ones, recency weights, batches of 192, at most
400 steps, NAdam. With the same batches it gives fsrs-rs's parameters to 4 decimals.
100,000 reviews take about 2 seconds. If the new parameters don't predict your
reviews better than the current ones, it asks before using them.

The menu saves the result at once. **Settings… › Optimizer** works with the settings as
they are in the window and puts the result there, so it can be compared with FSRS-6
before **Save**; closing the window stops it. Both use `training.py`.

It trains on the cards that will use the parameters: not on decks with their own or
decks FSRS-7 isn't used for. Among those it takes the cards and reviews Anki's own
optimizer takes:

- Every preset has a search field in Deck Options, below the FSRS parameters. If it's empty,
  as it normally is, all cards count that aren't suspended. If there is a search, it picks the
  cards, suspended ones too if it finds them. A search with a mistake stops the training
  with a message.
- Cards in filtered decks count for their home deck.
- "Ignore cards reviewed before" is that of the preset. Cramming isn't used, nor anything
  before a card was reset or learned again, nor cards whose first answers are missing.

There are three differences. A search can't add cards of decks that don't use the parameters.
The reviews of deleted cards, which stay in Anki's log, are never used; Anki uses them if the
search is exactly `deck:*`. Entries with a rating other than 1 to 4, from a damaged log, are
skipped; Anki's optimizer stops with an error.

It needs 400 reviews; Anki has no such limit. With fewer, new parameters usually predict
reviews that weren't trained on worse than the default ones do, and the comparison after
training can't show that, because it uses the same reviews.

Also with more, reviews can say little about long intervals: if you remembered nearly every
card within a few days, months fit as well as weeks. So it looks at the interval after a
first Good. If that is at least a week and 1.5 times that of the default parameters, 20
cards must back it up: they waited at least half that long after a first Good, or were
forgotten before that (after at least half a day). If not, then

- with fewer than 1,000 reviews the default parameters are used and the message says why;
  your current ones stay if they pass this test and fit these reviews better;
- with more it asks first, unless your current parameters already give such intervals.

The number of reviews it shows leaves out the first answer of every card. Same-day reviews
in it are those on the same Anki day as the answer before, not within 24 hours.

## Comparison with FSRS-6
**Settings… › Compare with FSRS-6** only reads. `comparison.py` calculates and `charts.py`
draws. The FSRS-6 side is a port of fsrs-rs's `model_v6.rs` with the parameters, desired
retention and maximum interval from Deck Options; the FSRS-7 side uses the settings as they
are in the window, saved or not. In collections with more than 20,000 cards it looks at a
random 20,000.

Every graph covers all decks that FSRS-7 schedules, each card with the parameters of its own
deck. No deck is picked out, so the graphs work the same in every collection.

- **How much you remember:** for every answer after a card's first, what each version
  predicted just before it, averaged by the time since the last answer, next to the share you
  remembered. The box beside it shows only the answers after Again, Hard, Good or Easy, or
  only the first review of new cards. Groups have at least 30 answers and never mix less and
  more than a day. With fewer than two such groups it shows what each version expects of a new
  card instead, averaged over the decks by their number of cards, and says so.
- **How reliable the predictions are:** answers after a day or more, grouped by what was
  predicted, against the share you remembered. Same-day answers are left out here and in the
  log loss, because FSRS-6 doesn't predict them.
- **Cards due in the next 30 days:** the dates each version would give if all review cards
  were rescheduled now, without spreading them out. Later repeats aren't simulated.

If you optimized, the parameters were trained on these same reviews, so this isn't an
independent test. The text below the graphs says so, and also when only one version was
optimized.

## My progress
Only reads as well: `knowledge.py` calculates and `progress_window.py` draws. It replays the
review history of every studied card in the decks FSRS-7 is used for, with the current
parameters.

- **Expected and remembered:** for every answer except the first on a new card, the recall
  predicted just before it, averaged, next to the share that wasn't Again. Same-day repeats
  count. "Normal luck" is up to two standard deviations. The advice to optimize appears after
  400 answers in 30 days that are at least 5 percentage points off.
- **What you know:** the sum of every studied card's chance of recall, suspended cards
  included. Earlier days are calculated for the cards that exist now. With more than 20,000
  cards the graph uses 20,000 picked at random, scaled to end at the exact number.

## Insights and the main screen
All of this only reads. `insights.py` calculates for the **Insights** tab in Settings
(`insights_tab.py`), `main_screen.py` draws the graph under the deck list.

- **When today's cards come back:** learning cards that are due later on Anki's current day,
  as a sentence and a graph of how many are back by when. Nothing is shown if there are
  none, if FSRS-7 is off, or if it is switched off on the General tab (`showComingBack`;
  it isn't part of the script). An error here never stops Anki's main screen.
- **Cards that eat your time:** the time of every answer in the last 30 days, as Anki
  recorded it. Listed are cards forgotten (Again) at least twice in that time, not counting
  the day of their very first answer; suspended cards are left out. At most 20, the most
  time first.
- **Memory of a card**, also in **FSRS-7 card info**: the chance of recall after each of the
  last 10 answers, replayed from the review history with the parameters in the window, until
  the next answer; after the last one until the card is due or now. The two parts are the
  curves of `s7` and `f7` alone; the chance is their weighted mean. Every interval is
  equally wide.
- **What each retention costs** (`advisor.py`): plays the next 365 days through with FSRS-7 as the
  memory, once for each retention from 70% to 95% and the one that is set, always with the same random numbers.
  Decks with their own retention are calculated separately. Up to 1,000 active cards start from
  their state now, 500 new ones from states after real first days, and the result is scaled up. New cards come at the pace of
  the last 90 days, until there are none left. A review costs what this user's reviews took on average in the last
  year: all the time for a card on one day together, separately for days that began with Again and
  for others. A forgotten card is answered Good ten minutes later. Reviews are on time and at least a day apart;
  load balancing isn't included. It needs 100 days with a remembered and 20 with a forgotten card.
  It gives no recommendation: what one more known card is worth is for the user to decide.
- Opening cards in the browser closes Settings first, because Anki's other windows can't be
  used while it is open.

## Two copies on one computer
Anki keeps a copy from a file in the folder `fsrs7_sync` and one from AnkiWeb in a folder
named after its number, and runs both. At the start, the newest copy (of two equal ones that
from AnkiWeb) offers to switch the others off. It only marks them as disabled, like the
button in Anki's add-on list; the collection isn't touched (`second_copy.py`).

## Building and releasing
`./build.sh` packs the add-on. For a release, set `human_version` in `manifest.json`,
tag that commit with the same number (e.g. `1.6.1`) and attach `fsrs7_sync.ankiaddon`.

## Tests
`tests/run_all.sh` runs them all; `CLAUDE.md` says how to set it up. Most need `pip install anki` and node;
the last eleven also need `aqt pyqt6 pyqt6-webengine` and
`QT_QPA_PLATFORM=offscreen`.

```
python tests/test_math.py .            # model and optimizer against fsrs-rs
python tests/test_optimizer.py .       # from the review log to new parameters, against Anki and fsrs-rs
python tests/test_history.py .         # review-log rules
python tests/test_log_snapshot.py .    # noticing edited histories
node   tests/test_script.js .          # the scheduler script on its own
python tests/test_balance.py .         # load balancing against Anki's own
python tests/test_rising.py .          # retention that rises with stability: script, Python and moved cards
python tests/test_comparison.py .      # FSRS-6 side against Anki's own, and the averages
python tests/test_knowledge.py .       # the numbers of My progress, counted again the slow way
python tests/test_insights.py .        # Insights and the main screen, counted again in another way
python tests/test_advisor.py .         # what each retention costs, played through again day by day
python tests/test_e2e.py .             # real Anki backend, install to removal
python tests/test_sync_conflict.py .   # two devices and Anki's sync server
python tests/replay_check.py . DATA    # replay review logs, check every decision
python tests/test_sync_settings.py .   # settings on several devices and a phone
python tests/test_random_sync.py .     # two computers and a phone used at random
python tests/test_two_copies.py .      # two copies on one computer, with Anki's add-on manager
python tests/test_ui.py .              # menus, dialogs, automatic upkeep
python tests/test_random_use.py .      # random sequences of everything a user can do
python tests/test_random_windows.py .  # random clicks and keys in the windows
python tests/test_real_anki.py .       # the real Anki app and its reviewer
python tests/test_real_sync.py .       # the real app and its sync at startup
python tests/test_real_dialogs.py .    # messages after an operation in the real app
python tests/test_helper_compat.py . HELPER_DIR   # FSRS Helper's own code
python tests/test_helper_real.py . HELPER_DIR     # both in the real Anki, every function of Helper
```
