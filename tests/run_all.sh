#!/bin/bash
# Runs every test on the packed add-on, in four groups at the same time (about 3 minutes).
#
#   tests/run_all.sh [HELPER_DIR] [SEED]
#
# HELPER_DIR: a checkout of open-spaced-repetition/fsrs4anki-helper with its submodules;
#   without it, the two tests with FSRS Helper are skipped.
# SEED: first seed of two of the random tests (default 0); another one tries other cases.
# PYTHON: the Python with anki, aqt, pyqt6 and pyqt6-webengine (default python3).
# Needs node, zip, unzip and faketime. See "Setting up" in CLAUDE.md.
cd "$(dirname "$0")/.." || exit 2
P=${PYTHON:-python3}; HELPER=$1; SEED=${2:-0}
export QT_QPA_PLATFORM=offscreen
for tool in node zip unzip faketime; do command -v $tool >/dev/null || { echo "$tool is missing"; exit 2; }; done
$P -c "import anki, aqt, PyQt6.QtWebEngineWidgets" || { echo "Anki is missing in $P"; exit 2; }
T=$(mktemp -d); B=$T/addon; O=$T/out; mkdir "$B" "$O"
./build.sh >/dev/null && unzip -q fsrs7_sync.ankiaddon -d "$B" || exit 2

# made-up reviews for the replay
$P - "$T/reviews.csv" <<'PY'
import csv, random, sys
rng = random.Random(7)
with open(sys.argv[1], "w", newline="") as f:
    out = csv.writer(f)
    out.writerow(["card_id", "rating", "elapsed_seconds"])
    for card in range(300):
        for i in range(rng.randint(3, 40)):
            gap = -1 if not i else int(60 * 10 ** rng.uniform(0, 4.7))  # a minute to two months
            out.writerow([card, rng.choices([1, 2, 3, 4], [18, 12, 60, 10])[0], gap])
PY

r() {
  local name=$1 start=$SECONDS code; shift
  timeout 300 "$@" >"$O/$name.txt" 2>&1; code=$?
  echo "$name $code $((SECONDS - start))" >>"$O/results"
}
t() { local name=$1; shift; r "$name" "$P" "tests/test_$name.py" "$@"; }

# Real Anki apps that run at the same time need another user name: Anki allows one per user.
(
  t ui "$B"; t sync_settings .; t sync_conflict .; t two_copies "$B"
  if [ -n "$HELPER" ]; then t helper_compat . "$HELPER"; t helper_real "$B" "$HELPER"; fi
  r replay "$P" tests/replay_check.py . "$T/reviews.csv" --cards 40
) &
(
  t e2e "$B"; t history .; t log_snapshot .; t balance "$B"; t rising "$B"; t math .; r script node tests/test_script.js .
  t comparison "$B"; t knowledge "$B"; t insights "$B"; t advisor "$B"; t random_use . 60
) &
( export LOGNAME=fsrs7a USER=fsrs7a; t real_anki "$B"; t optimizer "$B"; t real_sync . ) &
( export LOGNAME=fsrs7b USER=fsrs7b; t real_dialogs "$B"; t random_sync . 7 "$SEED"; t random_windows . 30 "$SEED" ) &
wait

while read -r name code _; do
  [ "$code" = 0 ] || { echo "== $name failed (exit code $code)"; tail -n 15 "$O/$name.txt"; }
done <"$O/results"
echo "slowest: $(sort -k3 -nr "$O/results" | head -4 | awk '{printf "%s %ss  ", $1, $3}')"
[ -n "$HELPER" ] || echo "skipped: helper_compat, helper_real (no HELPER_DIR)"
echo "$(awk '$2 == 0' "$O/results" | wc -l) of $(wc -l <"$O/results") passed"
if awk '$2 != 0 {bad = 1} END {exit bad}' "$O/results"; then rm -rf "$T"; else echo "output: $O"; exit 1; fi
