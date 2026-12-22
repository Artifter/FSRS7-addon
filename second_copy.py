"""Two copies of this add-on on one computer, such as a file from GitHub and later the
one from AnkiWeb: Anki keeps them in two folders and runs both."""
import json
import os
import re


def _is_copy(mgr, folder):
    return os.path.exists(os.path.join(mgr.addonsFolder(folder), "fsrs7_glue.js"))


def version(mgr, folder):
    try:
        with open(os.path.join(mgr.addonsFolder(folder), "manifest.json"), encoding="utf-8") as f:
            found = str(json.load(f)["human_version"])
        return "1.0.0" if found.startswith("20") else found  # the first version had a date there
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _rank(mgr, folder):
    """The newest copy should stay; of two equal ones that from AnkiWeb, which gets updates."""
    return [int(x) for x in re.findall(r"\d+", version(mgr, folder))], folder.isdigit(), folder


def others(mgr, own):
    """(copies that should go, whether a better one than this is here); only those switched on."""
    found = [f for f in mgr.allAddons() if f != own and _is_copy(mgr, f) and mgr.addon_meta(f).enabled]
    mine = _rank(mgr, own)
    return [f for f in found if _rank(mgr, f) < mine], any(_rank(mgr, f) > mine for f in found)


def describe(mgr, folder):
    return (f"version {version(mgr, folder) or 'unknown'}, "
            + ("from AnkiWeb" if folder.isdigit() else "installed from a file"))


def switch_off(mgr, folder):
    """Without mgr.toggleEnabled: there the other copy would ask whether to stop FSRS-7 as well."""
    meta = mgr.addon_meta(folder)
    meta.enabled = False
    mgr.write_addon_meta(meta)
