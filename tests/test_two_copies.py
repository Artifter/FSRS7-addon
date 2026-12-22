"""Two copies of the add-on on one computer: which one stays, with Anki's own add-on manager
and real folders. Usage: python tests/test_two_copies.py ADDON"""
import importlib.util
import itertools
import json
import os
import sys
import tempfile
import types

import aqt.addons

ADDON = os.path.abspath(sys.argv[1])
spec = importlib.util.spec_from_file_location("second_copy", os.path.join(ADDON, "second_copy.py"))
second_copy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(second_copy)
checks = 0


def check(cond, *what):
    global checks
    checks += 1
    assert cond, what


def manager(folders):
    """folders: {name: version, or None for an add-on that isn't this one, or "" without a manifest}"""
    root = tempfile.mkdtemp()
    for name, version in folders.items():
        os.mkdir(os.path.join(root, name))
        open(os.path.join(root, name, "__init__.py"), "w").close()
        with open(os.path.join(root, name, "meta.json"), "w") as f:
            json.dump({"name": "FSRS-7 Sync", "mod": 5, "max_point_version": -1, "own": "kept"}, f)
        if version is None:
            continue
        open(os.path.join(root, name, "fsrs7_glue.js"), "w").close()
        if version:
            with open(os.path.join(root, name, "manifest.json"), "w") as f:
                json.dump({"package": "fsrs7_sync", "human_version": version}, f)
    mgr = aqt.addons.AddonManager.__new__(aqt.addons.AddonManager)
    mgr.mw = types.SimpleNamespace(pm=types.SimpleNamespace(addonFolder=lambda: root))
    return mgr


FILE, WEB, OTHER = "fsrs7_sync", "908962359", "759844606"
for file, web, stays in [
    ("1.6.0", "1.6.1", WEB), ("1.4.1", "1.6.1", WEB), ("1.3.3", "1.6.1", WEB),
    ("2026.12.22", "1.6.1", WEB),  # the first version had a date there
    ("", "1.6.1", WEB), ("nonsense", "1.6.1", WEB),
    ("1.6.1", "1.6.1", WEB),       # equal: AnkiWeb's gets updates
    ("1.6.2", "1.6.1", FILE), ("1.10.0", "1.9.9", FILE), ("2.0", "1.6.1", FILE),
]:
    mgr = manager({FILE: file, WEB: web, OTHER: None})
    goes = FILE if stays == WEB else WEB
    check(second_copy.others(mgr, stays) == ([goes], False), file, web, "the one that stays speaks")
    check(second_copy.others(mgr, goes) == ([], True), file, web, "the other one is quiet")
    before = json.load(open(os.path.join(mgr.addonsFolder(goes), "meta.json")))
    second_copy.switch_off(mgr, goes)
    after = json.load(open(os.path.join(mgr.addonsFolder(goes), "meta.json")))
    check(after.pop("disabled") is True and {k: after[k] for k in before} == before, before, after)
    check(mgr.isEnabled(stays) and mgr.isEnabled(OTHER) and not mgr.isEnabled(goes))
    check(second_copy.others(mgr, stays) == ([], False), "nothing left to say")

for own in (FILE, WEB):  # one copy only
    check(second_copy.others(manager({own: "1.6.1", OTHER: None}), own) == ([], False), own)

# any number of copies: exactly one speaks, and it names all others
for versions in itertools.product(("1.4.1", "1.6.1", "2026.12.22", ""), repeat=3):
    mgr = manager(dict(zip((FILE, WEB, "copy"), versions)))
    said = [second_copy.others(mgr, f) for f in (FILE, WEB, "copy")]
    check(sum(not better for _, better in said) == 1 and max(len(go) for go, _ in said) == 2, versions, said)

mgr = manager({FILE: "1.4.1", WEB: "1.6.1", "copy": ""})
check(second_copy.describe(mgr, FILE) == "version 1.4.1, installed from a file")
check(second_copy.describe(mgr, WEB) == "version 1.6.1, from AnkiWeb")
check(second_copy.describe(mgr, "copy") == "version unknown, installed from a file")
check(second_copy.describe(manager({FILE: "2026.12.22"}), FILE) == "version 1.0.0, installed from a file")
print(f"TWO COPIES OK ({checks} checks)")
