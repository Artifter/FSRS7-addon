# FSRS-7 Sync
**FSRS-7 for Anki, including on your phone**

I made an add-on that lets you use FSRS-7 in regular Anki. The big difference from FSRS-6 is that it looks at the exact time between reviews instead of counting whole days, so it can also schedule reviews within the same day.

You install it on your computer, turn it on and sync. After that, AnkiMobile and AnkiDroid use FSRS-7 too, with nothing to install on your phone.

**You need Anki 26.11 or newer.** The add-on is free, open source and unofficial: it isn't made by Anki or the FSRS team. It's also new, so try it on one deck first.

![A card during review, with FSRS-7 ✓ in the corner](docs/screenshots/review.png)

*The small "FSRS-7 ✓" in the corner means FSRS-7 is scheduling this card. The ✓ turns green once FSRS-7 has also chosen the date the card came back on; until then that date is still from before. The numbers under it are optional.*

## Why FSRS-7?

You forget fastest in the first few hours, and FSRS-7 takes that into account. Say you press Again on a new card and then Good. If you waited a minute before the Good, the card comes back in 27 minutes. If you waited an hour, it comes back in 2 hours. FSRS-6 treats both the same.

There are no learning steps to set up either. If you fail a new card and then keep getting it right, it comes back after about 1 minute, 27 minutes, 4 hours, 1 day and 4 days. (These times use the default parameters and 90% desired retention.)

It also predicts your memory better, mostly for same-day reviews. In the [srs-benchmark](https://github.com/open-spaced-repetition/srs-benchmark), with about 10,000 Anki users, the prediction error drops from 0.384 to 0.321 when same-day reviews count. For reviews a day or more apart the gain is small: 0.346 to 0.340. (This is log loss, so lower is better.)

## See how you're doing

**My progress** compares what FSRS-7 expected you to remember today with what you really remembered. It also shows how many cards you know right now, and how that changed over the last 90 days.

![The My progress window](docs/screenshots/my-progress.png)

## When will today's cards come back?

FSRS-7 picks delays like 27 minutes or 4 hours, so it's hard to guess when to study again. The add-on shows it under your deck list: when the first card comes back, when about half of them will be there, and when all of them will.

![The deck list, with a graph of when today's cards come back](docs/screenshots/main-screen.png)

You can switch this off in **Settings**.

## Find the cards that waste your time

**Settings › Insights** lists the cards you keep forgetting, with the ones that took the most time first, and shows how much of your last 30 days went into them. It's often quicker to rewrite, split or suspend such a card than to keep repeating it. You can open them in the browser from there.

**What each retention costs**, in the same place, plays through the next year with your own cards and answer times. For several retentions it shows the time a day, how many cards you would know in a year and what each extra card costs. It's an estimate, not a promise.

![The Insights tab, with the cards that took the most time](docs/screenshots/costly-cards.png)

Choose **Show its memory** to see how your memory of a card faded and recovered over its last reviews. The blue line is the chance that you remember it. FSRS-7 calculates that from two parts: a short-term one that usually fades fast and a long-term one that lasts.

![The memory of one card after each of its last reviews](docs/screenshots/card-memory.png)

## No more overloaded days

When you study on a computer, FSRS-7 now avoids days that are already full, using the same rules as Anki's own load balancer. It follows your Easy Days too, and it keeps cards of the same note apart if you bury review siblings. When you move cards to FSRS-7 dates, busy days and Easy Days count as well.

There's nothing to set up: it's on unless you switched off Anki's load balancer or **Spread out due dates** in the add-on's settings. A phone can't count your due cards for FSRS-7, so due dates are only spread out at random there.

## Compare it with FSRS-6

Not sure it's better for you? **Settings › Compare with FSRS-6** checks both against your own past reviews, and shows how many cards each would give you over the next 30 days. Looking doesn't change anything.

![FSRS-6 and FSRS-7 compared in a graph (simulated reviews)](docs/screenshots/compare.png)

## Move your cards when you're ready

Your existing cards keep their dates until you move them. You'll see how many would be due before anything changes, and you can start with a single deck. If you don't like the result, use **Edit › Undo** right away.

![The window for moving cards, with the number of due cards before and after](docs/screenshots/move-cards.png)

## Settings

Everything is in one window and syncs to your other devices.

![The settings](docs/screenshots/settings.png)

A deck can have its own retention, maximum interval and parameters. That's handy before an exam, when you want a shorter maximum. Move the deck's cards afterwards, so the new maximum applies to them too.

**Experimental:** **Settings** can aim lower for young cards and higher for mature ones. The idea is to spend less time for nearly the same knowledge, but it isn't proven in real use. It's off unless you tick it. Move your cards afterwards.

![Settings for single decks](docs/screenshots/decks.png)

You can also right-click a card to see its FSRS-7 values, add them as columns in the browser, or use **Check my cards** to find out why cards are due and how many of them already have an FSRS-7 date.

## Getting started

1. In Anki, choose **Tools › Add-ons › Get Add-ons…**, paste the code **908962359** and restart Anki. You'll find the add-on under **Tools › FSRS-7 Sync**. ([Page on AnkiWeb](https://ankiweb.net/shared/info/908962359), [file to download](https://github.com/Artifter/FSRS7-addon/releases/latest))
2. Choose **Adapt FSRS-7 to my memory (optimize)…** If you have fewer than 400 reviews, choose **Switch FSRS-7 on** instead. That's all you need then.
3. Sync all your devices and make a backup (**File › Create Backup**).
4. Choose **Move my cards to FSRS-7 dates (reschedule)…**
5. Sync again, and sync your phone before you study on it.

**Already installed it from a file?** Delete that copy in **Tools › Add-ons**, or you'll see the menu twice. When Anki asks whether to remove FSRS-7 from your collection, choose **Cancel** to keep your cards and settings as they are.

## Good to know

- Desired retention, maximum interval and learning steps in Deck Options stop working. You set retention and maximum interval in the add-on instead. Daily limits, card order, burying and leeches work as usual.
- If you prefer your own learning steps, switch off "Let FSRS-7 choose learning and relearning delays" in **Settings**.
- Don't use "Reschedule cards on change" in Deck Options while FSRS-7 is on. It moves your cards back to FSRS-6 dates. If that happens, move them again as in step 4.
- Anki's own statistics still show FSRS-6 values.
- If you use FSRS Helper, install this add-on on every computer that has it.

## Going back

The add-on never changes your notes, past reviews or Anki's own FSRS data. It only changes when cards are due.

1. Choose **Remove FSRS-7 completely…**, then sync all your devices. Do this before you study on them or delete the add-on, or FSRS-7 will keep running.
2. In Deck Options, optimize FSRS, tick "Reschedule cards on change" and save.

Just want a break? Choose **Switch FSRS-7 off for now…**

## Questions and bugs

Found a bug? Please [report it](https://github.com/Artifter/FSRS7-addon/issues) with your Anki version and what you did. How everything works is in the [technical details](docs/TECHNICAL.md).

The code was written by Claude, reviewed by Claude and me, and has automated tests. The license is [GNU AGPL](LICENSE), version 3 or later, copyright (C) 2026 Artifter. FSRS-7 itself is by [Open Spaced Repetition](https://github.com/open-spaced-repetition); the maths and optimizer are ported from [fsrs-rs](https://github.com/open-spaced-repetition/fsrs-rs) ([notice](THIRD-PARTY.txt)).

*The pictures show a made-up sample collection.*
