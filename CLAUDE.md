# FSRS-7 Sync: notes for working on this repository

An Anki add-on that schedules stock Anki with FSRS-7 through the synced custom scheduling
script. How it works is in `docs/TECHNICAL.md`; read the section on what you change first.

## Never
- **Never put anybody's review data in this repository**: no review logs, collections or data
  sets, nothing calculated from them, no deck names, and none of it in commit messages or release notes.
  Tests make up their own data.
- Never change the review log, notes, Deck Options or Anki's memory state. Everything the
  add-on does can be removed again, and Anki then goes on with FSRS-6.
- No credentials or personal details, in files or commits.

## Layout
| File | What it does |
|---|---|
| `fsrs7_core.js`, `fsrs7_glue.js` | the scheduling script, which also runs on phones |
| `fsrs7.py`, `history.py` | the same model in Python; which reviews count |
| `collection_ops.py` | settings, installing and removing the script, repairing and moving cards, checks |
| `balance.py` | load balancing and Easy Days, for the script and for moving cards |
| `__init__.py` | menus, hooks into Anki, automatic upkeep, sync |
| `settings_record.py` | notices when a sync brings back older settings |
| `optimizer.py`, `training.py` | learning parameters from the review log |
| `settings_dialog.py`, `move_dialog.py`, `progress_window.py`, `insights*.py`, `main_screen.py`, `charts.py`, `comparison.py`, `knowledge.py` | windows and graphs |
| `helper_compat.py`, `second_copy.py` | FSRS Helper; two copies of the add-on |

`balance.py` and the balancing in `fsrs7_glue.js` are the same formulas twice, like `fsrs7.py` and
`fsrs7_core.js`. Change both.

## Rules for changes
- Only the newest Anki is supported (`min_point_version` in `manifest.json`).
- If `fsrs7_core.js` or `fsrs7_glue.js` changes, raise `SCRIPT_VERSION` in `collection_ops.py` and store the
  new hash in `tests/script_version.json` (`tests/test_ui.py` prints it). If the stored settings
  change, raise `SCHEMA_VERSION` and extend `migrate()` and `validate()`.
- Other computers may have an older version, and phones have only the script. The script must work without the add-on, and
  fall back to Anki's own interval if anything fails.
- A new `.py` file has to be added to `build.sh`.
- Texts for users are short and in plain words. New options go into **Settings**, not into the menu.
- What the move window shows must be exactly what moving then does.
- README for users, `docs/TECHNICAL.md` for details: update them with the code.

## Tests
`docs/TECHNICAL.md` lists them all. Run all of them before merging to `main`: many take the
unpacked build instead of `.`, so run `./build.sh` first.

## Branches and releases
- New features go to `experimental`, fixes to `main`; `main` is what gets released.
- `human_version` in `manifest.json` and the tag are the same, without a "v" (`1.6.4`).
- The owner publishes releases and the AnkiWeb version (908962359). Commit and push only when asked.
- Commits list `Co-Authored-By: Artifter <62219322+Artifter@users.noreply.github.com>`.
