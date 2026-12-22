**FSRS-7 for normal Anki, on your computer and your phone.** This add-on schedules your cards with FSRS-7, which counts in exact time instead of whole days. Install it on your computers, sync, and your phone uses FSRS-7 too, with nothing to install there.

**Needs Anki 26.11 or newer.** Free and open source. This is an unofficial add-on: it isn't made by Anki or by the FSRS team.

<img src="https://raw.githubusercontent.com/Artifter/FSRS7-addon/main/docs/screenshots/review.png">

*The small "FSRS-7 ✓" in the corner tells you FSRS-7 is scheduling this card. The numbers under it are optional.*

### Why FSRS-7?

- **It understands same-day reviews.** Memory changes fastest in the first hours. After Again, a Good one minute later brings the card back in 27 minutes, but a Good one hour later brings it back in 2 hours. FSRS-6 treats both the same.
- **No learning steps to set up.** FSRS-7 chooses the first delays too. A new card you fail and then get right comes back after about 1 minute, 27 minutes, 4 hours, 1 day and 4 days.
- **It predicts better.** In the public [srs-benchmark](https://github.com/open-spaced-repetition/srs-benchmark) with about 10,000 Anki users, its prediction error (log loss, lower is better) is 0.321 instead of 0.384 for FSRS-6 when same-day reviews count. For reviews after a day or more the gain is small: 0.340 instead of 0.346.

(The times are for the default parameters and 90% desired retention.)

### See how you're doing

**My progress** shows what FSRS-7 expected you to remember today and what you really remembered. It also shows how many of your cards you know right now, and how that number grew over the last 90 days.

<img src="https://raw.githubusercontent.com/Artifter/FSRS7-addon/main/docs/screenshots/my-progress.png">

### Compare it with FSRS-6 on your own reviews

See which version fits you better. **Settings › Compare with FSRS-6** shows how much you really remembered next to what both versions predicted. It can also show how many cards would come due over the next 30 days. It changes nothing.

<img src="https://raw.githubusercontent.com/Artifter/FSRS7-addon/main/docs/screenshots/compare.png">

### Move your cards when you're ready

You see how many cards would be due before anything changes. You can start with a single deck, and Edit › Undo takes it back.

<img src="https://raw.githubusercontent.com/Artifter/FSRS7-addon/main/docs/screenshots/move-cards.png">

### Settings that sync

Everything is in one window, and your other devices follow after a sync.

<img src="https://raw.githubusercontent.com/Artifter/FSRS7-addon/main/docs/screenshots/settings.png">

Single decks can have their own retention, maximum interval and parameters, for example a shorter maximum before an exam.

<img src="https://raw.githubusercontent.com/Artifter/FSRS7-addon/main/docs/screenshots/decks.png">

### Also included

- **Optimizer:** adapts FSRS-7 to your memory, for all decks or for a single one.
- **Check my cards:** compares every card with its review history and explains why cards are due.
- **FSRS-7 card info:** right-click a card, or add the FSRS-7 columns in the browser.
- **Works next to FSRS Helper.** Install this add-on on every computer that has FSRS Helper.

### Getting started

1. Install the add-on and restart Anki. Everything is in **Tools › FSRS-7 Sync**.
2. Choose **Adapt FSRS-7 to my memory (optimize)…**
3. Sync all your devices, then choose **Move my cards to FSRS-7 dates (reschedule)…**
4. Sync again, and sync your phone before you study on it.

**Did you install it from GitHub before?** Delete that copy in Tools › Add-ons, or you'll see the menu twice. When it asks whether to remove FSRS-7 from your collection, choose **Cancel**: your cards and settings stay.

### Good to know

- **Some Deck Options stop applying:** desired retention, maximum interval, learning steps, Easy Days and the load balancer. Set the first three in the add-on. Daily limits, card order, burying and leeches work as usual.
- **Don't use "Reschedule cards on change" in Deck Options** while FSRS-7 is on. It moves your cards back to FSRS-6 dates. If it happens, repeat step 3.
- **Anki's own statistics still show FSRS-6 values.**
- **Do you prefer your own learning steps?** Switch off "Let FSRS-7 choose learning and relearning delays" in Settings.

### Going back

Your notes, past reviews and Anki's own FSRS data are never changed.

1. Choose **Remove FSRS-7 completely…**, then sync all your devices before you study on them or delete the add-on.
2. In Deck Options, optimize FSRS, tick "Reschedule cards on change" and save.

Only want a break? Choose **Switch FSRS-7 off for now…**

### Questions and bugs

Please report them on [GitHub](https://github.com/Artifter/FSRS7-addon/issues), with your Anki version and what you did.

The [source code](https://github.com/Artifter/FSRS7-addon) and the [technical details](https://github.com/Artifter/FSRS7-addon/blob/main/docs/TECHNICAL.md) are there too. Licensed under the GNU AGPL, version 3 or later. FSRS-7 is by [Open Spaced Repetition](https://github.com/open-spaced-repetition).

*The pictures show an invented sample collection.*
