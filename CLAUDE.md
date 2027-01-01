# FSRS-7 Sync: guide for working on this repository

An Anki add-on that schedules stock Anki with FSRS-7. It puts a script into Anki's custom scheduling field, which
syncs, so AnkiMobile and AnkiDroid use FSRS-7 too. AnkiWeb code: 908962359.

This file says where things are and what to watch out for. **How and why everything works is in
`docs/TECHNICAL.md`: read the section on what you change first.**

## Never
- **Never put anybody's review data in this repository**: no review logs, collections or data sets, nothing
  calculated from them, no deck names, and none of it in commit messages or release notes. Tests and pictures use
  made-up data.
- Never change the review log, notes, Deck Options or Anki's memory state. Everything the add-on does can be
  removed again, and Anki then goes on with FSRS-6.
- No credentials or personal details, in files or commits.

## Setting up
Only the newest Anki is supported (`min_point_version` in `manifest.json`; 261100 is 26.11). Python 3.13, node, and:

```bash
python3 -m venv ~/ankienv && ~/ankienv/bin/pip install anki aqt pyqt6 pyqt6-webengine pyarrow
```

```bash
sudo apt-get install -y faketime zip unzip
```

```bash
git clone --recurse-submodules https://github.com/open-spaced-repetition/fsrs4anki-helper ~/fsrs-helper
```

Keep these outside the repository. The sources this add-on follows, worth having next to it: `ankitects/anki`
(`rslib/src/scheduler`) and `open-spaced-repetition/fsrs-rs` (`src/model_v7.rs`, `src/training*.rs`).

## Building and testing
```bash
./build.sh
```

```bash
PYTHON=~/ankienv/bin/python tests/run_all.sh ~/fsrs-helper
```

`build.sh` makes `fsrs7_sync.ankiaddon`. `run_all.sh` builds it, runs all 25 tests on it in about 3 minutes and
shows the output of what failed. Run it before every merge to `main`, and with another seed (second argument) after
larger changes. While working, run single tests; `docs/TECHNICAL.md` lists what each one is for:

```bash
QT_QPA_PLATFORM=offscreen ~/ankienv/bin/python tests/test_ui.py .
```

| You changed | Run at least |
|---|---|
| the script (`*.js`) | `test_script.js` (node), `test_rising.py`, `test_e2e.py`, `replay_check.py`, `test_real_anki.py` |
| `balance.py` | `test_balance.py`, `test_e2e.py`, `test_real_anki.py` |
| `fsrs7.py`, `optimizer.py`, `training.py` | `test_math.py`, `test_optimizer.py` |
| `collection_ops.py` | `test_e2e.py`, `test_random_use.py`, `test_ui.py` |
| settings or sync | `test_sync_settings.py`, `test_sync_conflict.py`, `test_random_sync.py`, `test_real_sync.py` |
| windows, menus | `test_ui.py`, `test_random_windows.py`, `test_real_dialogs.py` |
| `helper_compat.py` | `test_helper_compat.py`, `test_helper_real.py` |

- `test_real_*.py` and `test_helper_real.py` start the real Anki app offscreen in a throwaway folder; the
  `*_driver.py` files run inside it as a second add-on. Two apps at once need different `USER`/`LOGNAME`, because
  Anki allows one per user.
- Tests load the add-on as a package from the folder given as the first argument (the repository or an unpacked build).
- A fixed bug gets a test that fails without the fix. Results are compared with something independent: Anki's
  own code, fsrs-rs, or the same number counted another way.
- A test that fails only now and then is a finding: look for the cause, don't just run it again.

## Files
| File | What it does |
|---|---|
| `fsrs7_core.js` | the FSRS-7 formulas for the script |
| `fsrs7_glue.js` | the scheduling script: reads Anki's states, sets the four intervals, label on the card |
| `fsrs7.py` | the same formulas in Python |
| `history.py` | which reviews of the log count, and replaying them |
| `collection_ops.py` | everything that is written to a collection: settings, script, states, moving cards, checks, removal. No GUI imports |
| `balance.py` | load balancing and Easy Days: counts for the script, days for moved cards |
| `log_snapshot.py` | notices cards whose history was edited (file in `user_files`) |
| `settings_record.py` | notices when a sync brings back older settings (file in `user_files`) |
| `__init__.py` | menu, hooks into Anki (registered at the end), automatic upkeep, sync |
| `names.py` | the menu's texts, also used in messages |
| `optimizer.py`, `training.py` | the optimizer; choosing the cards and judging the result |
| `settings_dialog.py` | the settings window; its tabs are here, in `charts.py` and `insights_tab.py` |
| `charts.py`, `comparison.py` | graphs (`Plot`) and the FSRS-6 comparison; its calculations |
| `insights_tab.py`, `insights.py`, `advisor.py` | Insights and card info; their calculations; what each retention costs |
| `progress_window.py`, `knowledge.py` | My progress; its calculations |
| `main_screen.py`, `move_dialog.py`, `pick.py` | graph under the deck list; window for moving cards; choosing a deck |
| `helper_compat.py`, `second_copy.py` | FSRS Helper; two copies of the add-on |

`docs/ankiweb-description.md` is the text on AnkiWeb.

## What is stored
- Config `cardStateCustomizer`: the script, between the `BEGIN`/`END FSRS7-SYNC` markers. Other code there stays as it is.
- Config `fsrs7SyncConfig`: the settings (`DEFAULT_CONFIG` in `collection_ops.py` lists them). `SCRIPT_KEYS` are the ones the script gets.
- Each card's customData: `s7` slow stability, `f7` fast stability, `d7` difficulty, `t7` last answer, `i7` the interval FSRS-7 chose (green ✓). Anki allows
  100 bytes for customData, which other add-ons share.
- `user_files/`: files of this computer, not synced.

## What happens on an answer
1. Desktop: just before Anki runs the script, `on_card_text` puts the number of due cards into the page (`window.fsrs7Load`).
2. The script reads the card's state from customData (or starts from Anki's if it's missing or out of date),
   calculates the four intervals and new states, and changes Anki's `states` and `customData`. If anything fails, it puts Anki's own back.
3. Anki saves the answer as always.
4. Desktop: at startup, after a sync, after settings change and at the deck list, `run_upkeep` compares states with the
   review log and repairs them.

## The same thing in two places: change both
- formulas: `fsrs7_core.js` and `fsrs7.py` (and, written out for speed, `batch_loss_grad` in `optimizer.py`)
- the range of days: `around()` in `fsrs7_glue.js` and `fuzz_range()` in `collection_ops.py`
- retention that rises with stability: `rising()` in `fsrs7_core.js` and `fsrs7.py`; intervals come from `interval_for()` in `collection_ops.py`
- whether FSRS-7 chose the date: `ours` in `fsrs7_glue.js` and `dated_by_fsrs7()` in `collection_ops.py`
- load balancing: `balanced()` in `fsrs7_glue.js` and `weights()`/`pick()` in `balance.py`
- texts: `README.md` and `docs/ankiweb-description.md`

## Rules for changes
- **Script changed:** raise `SCRIPT_VERSION` in `collection_ops.py` and store the new hash in
  `tests/script_version.json` (`tests/test_ui.py` prints it when it fails).
- **Stored settings changed:** raise `SCHEMA_VERSION` and extend `migrate()` and `validate()`.
- **New `.py` file:** add it to `build.sh`, or the packed add-on breaks although the repository works.
- Phones have only the script, and other computers may have an older version. The script must work without the add-on.
- The script's `ctx.seed` can be a BigInt; compare it as a string. Take it from Anki's scheduling context, don't calculate it.
- Automatic writes move a card's modification time only one second on, so that an unsynced answer from a phone wins.
  Changes the user starts save normally and are one undo step.
- Settings changed by the add-on itself wait for the first sync after Anki starts.
- What the move window shows must be exactly what moving then does (`planned_moves` for both), and moving
  twice must change nothing.
- FSRS Helper is only connected if its code looks as expected. While FSRS-7 is off, Helper works as if the add-on weren't there.
- Hooks run in Anki's main screens: an error in decoration (label, graph) must never stop reviewing.
- Slow work runs in the background (`QueryOp`/`CollectionOp`). Check with a collection of 20,000 cards or more.

## Texts and windows
- For users: short, plain words, no jargon, and honest about what it can't do.
- New options go into **Settings**, not into the menu. Avoid new options if a good default will do.
- Windows must work in light and dark mode, with long deck names and on small screens.
- Update `README.md`, `docs/ankiweb-description.md` and `docs/TECHNICAL.md` with the code. Pictures in `docs/screenshots`
  show an invented collection, at normal size (about 657 pixels wide). AnkiWeb loads them from `main`, so push them first.

## Branches and releases
- New features go to `experimental`, fixes to `main`; afterwards merge `main` into `experimental`. `main` is what gets released.
- Commit and push only when asked. Commits list
  `Co-Authored-By: Artifter <62219322+Artifter@users.noreply.github.com>`.
- `human_version` in `manifest.json` and the tag are the same, without a "v" (`1.6.4`).

A release:
1. Raise `human_version` on `main` and run all tests.
2. `./build.sh`, then check that the new files are in the package.
3. Check that no personal data is in the files, pictures or commit messages. Push.
4. The owner publishes the GitHub release (tag = version, with `fsrs7_sync.ankiaddon`) and uploads the same file
   and `docs/ankiweb-description.md` to AnkiWeb.
5. After updating, users sync the computer first, then the phone. Say so in the release notes.

## Decided already
- Anki's own load balancer can't be called from an add-on, so its rules are copied. Phones spread cards at random.
- The optimizer stays in Python, without extra packages: Anki add-ons can't rely on any.
- With few reviews the default parameters are used instead of long intervals that nothing backs up.
- No support for older Anki versions.
