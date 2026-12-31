#!/bin/sh
# Package the add-on as fsrs7_sync.ankiaddon
set -e
cd "$(dirname "$0")"
rm -f fsrs7_sync.ankiaddon
zip -q fsrs7_sync.ankiaddon __init__.py collection_ops.py balance.py helper_compat.py fsrs7.py history.py optimizer.py log_snapshot.py settings_dialog.py settings_record.py comparison.py charts.py names.py training.py move_dialog.py pick.py knowledge.py progress_window.py second_copy.py insights.py advisor.py insights_tab.py main_screen.py fsrs7_core.js fsrs7_glue.js manifest.json README.md LICENSE THIRD-PARTY.txt
echo "built fsrs7_sync.ankiaddon"
