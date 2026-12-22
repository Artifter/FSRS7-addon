# FSRS-7 Sync

An Anki add-on that schedules your reviews with **FSRS-7**. It works in normal
Anki (26.11 or newer), and your choice syncs: AnkiDroid, AnkiMobile and other
desktops use FSRS-7 too, without installing anything.

## Why FSRS-7
Older FSRS versions count time in whole days. FSRS-7 uses the exact time, so it
also understands what happens within a day, when memory changes fastest.

- **Same-day reviews.** Each card has a fast memory that fades within hours and a
  slow one that lasts. Waiting longer before you get a card right counts for more:
  after Again, a Good one minute later brings the card back in 27 minutes, but a
  Good one hour later brings it back in 2 hours. FSRS-6 treats both the same.
- **New cards.** Your first answer sets the starting point, and the same model
  takes over from there. There are no learning steps to set up. A card you fail
  and then get right comes back after about 1 min → 27 min → 4 h → 1 day → 4 days.

(Examples use the default parameters and 90% retention.)

It is also more accurate. Prediction error (log loss, lower is better) for about
10,000 Anki users in the
[srs-benchmark](https://github.com/open-spaced-repetition/srs-benchmark):

| | FSRS-6 | FSRS-7 |
|---|---|---|
| All reviews, same-day included | 0.384 | **0.321** |
| Reviews after a day or more | 0.346 | **0.340** |

## Setup
1. In Anki, choose **Tools › Add-ons › Get Add-ons…**, paste the code **908962359** and
   restart Anki. ([Page on AnkiWeb](https://ankiweb.net/shared/info/908962359). There is also a
   file in the [latest release](https://github.com/Artifter/FSRS7-addon/releases/latest),
   or build it with `./build.sh`.)
   **Did you install that file before?** Delete that copy in **Tools › Add-ons**, or you'll see
   the menu twice. When it asks whether to remove FSRS-7 from your collection, choose
   **Cancel**: your cards and settings stay.
2. In **Tools › FSRS-7 Sync**, choose **Adapt FSRS-7 to my memory (optimize)…**. It
   learns from your reviews, which takes seconds. (**Settings… › Optimizer** can do it too.)
3. Sync all your devices, then choose **Move my cards to FSRS-7 dates (reschedule)…**.
   It first shows how many cards would be due today and in the next weeks, and you can
   start with a single deck.
4. Sync again.

The add-on starts with the **desired retention** and **maximum interval** from your
Deck Options. From then on, change them in the add-on's **Settings…**, and repeat
step 3 to apply a change to existing cards. Single decks can have their own values,
for example a shorter maximum before an exam.

**See the difference first:** **Settings… › Compare with FSRS-6** looks at the reviews in
all your decks and shows how much you really remembered next to what both versions
predicted, and how many cards would come due over the next 30 days. It changes nothing.

## Good to know
- **Most interval options in Deck Options stop applying:** desired retention,
  maximum interval, learning steps, Easy Days and the load balancer. Daily limits,
  card order, burying and leeches work as usual.
- **Don't use "Reschedule cards on change"** in Deck Options. It moves your cards
  back to FSRS-6 dates. If that happens, repeat step 3.
- **Anki's own statistics still show FSRS-6.** For FSRS-7 values, right-click a
  card and choose **FSRS-7 card info**, or add the FSRS-7 columns in the browser.
- **Is it working?** Cards that FSRS-7 schedules show a small, faint **FSRS-7 ✓** in the
  corner while you review, also on your phone. No label: that card is left to Anki. In
  **Settings…** you can switch the label off, or add three numbers under it: difficulty (D),
  long-term stability (L) and short-term stability (S). **Tools › FSRS-7 Sync › Check my cards**
  compares every card with its review history and explains why cards are due. The top line
  of that menu says whether FSRS-7 scheduled your last answer.
- **How is it going?** **Tools › FSRS-7 Sync › My progress…** shows what FSRS-7 expected you
  to remember today and what you really remembered, and how many of your cards you know
  right now, with a graph of the last 90 days.
- **Many cards at once, even at night?** New cards studied together come back together,
  after minutes or hours. They can wait until morning. If you prefer the learning steps
  from Deck Options, switch off *Let FSRS-7 choose learning and relearning delays*.
- **FSRS Helper works alongside it.** Install this add-on on every computer that
  has FSRS Helper, or Helper will put cards back on FSRS-6 dates.
- **After changing settings, sync your phone before you study on it.** Otherwise Anki
  lets the phone's older settings win. The add-on notices that at its next sync, puts
  your newer settings back and tells you.
- **Several computers?** Update the add-on on all of them.

## Removing it
Your notes, past reviews and Anki's own FSRS data are never changed, so you can go
back at any time:

1. **Tools › FSRS-7 Sync › Remove FSRS-7 completely…**, then sync all your
   devices before you study on them or delete the add-on.
2. In Deck Options, optimize FSRS, tick **Reschedule cards on change** and save.

To stop only for a while, use **Switch FSRS-7 off for now…**.

## More
[Technical details](docs/TECHNICAL.md): what is stored, how syncing stays safe, the
optimizer, and the tests.

Licensed under the [GNU AGPL](LICENSE), version 3 or later. Copyright (C) 2026
Artifter. FSRS-7 is by
[Open Spaced Repetition](https://github.com/open-spaced-repetition); the maths and
optimizer are ported from [fsrs-rs](https://github.com/open-spaced-repetition/fsrs-rs)
([notice](THIRD-PARTY.txt)).
