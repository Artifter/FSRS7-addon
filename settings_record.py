"""Notices when a sync brings back older FSRS-7 settings (no Anki imports here).

Anki doesn't merge settings: the collection that was changed last replaces all
settings on the other side. A phone used before it has synced can therefore
overwrite newer settings, or bring FSRS-7 back after it was removed.

So every change of the settings gets an id, and the settings carry the ids of
the changes they are built on ("revision", newest first). Each computer keeps a
copy of the settings it saw last, outside the collection.
"""
import hashlib
import json
import os
import random
import time

KEEP = 200  # ids to remember: a computer that stayed off for long should still know its place
NOT_CONTENT = ("revision", "schemaVersion", "scriptVersion", "memoryRepairNeeded")


def content(cfg):
    """The settings themselves, without bookkeeping."""
    out = {k: v for k, v in (cfg or {}).items() if k not in NOT_CONTENT}
    out["decks"] = [{k: v for k, v in r.items() if k != "id"} for r in out.get("decks", [])]
    return out


def lineage(cfg):
    """Ids of the changes behind `cfg`, newest first. Settings from before this
    existed get an id made from their content, the same on every computer."""
    if not cfg:
        return []
    text = json.dumps(content(cfg), sort_keys=True)
    return list(cfg.get("revision") or ["0-" + hashlib.sha1(text.encode()).hexdigest()[:8]])


def changed(*based_on):
    """The lineage of a new change, based on one or more others."""
    ids = [f"{int(time.time() * 1000)}-{random.randrange(16 ** 6):06x}"]
    for other in based_on:
        ids += [i for i in other if i not in ids]
    return ids[:KEEP]


def when(cfg):
    """When the settings were last changed (ms), 0 if unknown."""
    return int((lineage(cfg) or ["0-"])[0].split("-")[0])


def compare(mine, theirs):
    """How the collection's settings (`theirs`) relate to this computer's copy:
    "same", "newer", "older", or "both" if both were changed separately."""
    if not mine:
        return "newer"
    if not theirs:
        return "older"
    a, b = lineage(mine), lineage(theirs)
    if a[0] == b[0]:
        return "same"
    if a[0] in b:
        return "newer"
    if b[0] in a or not theirs.get("revision"):
        return "older"
    return "same" if content(mine) == content(theirs) else "both"


def differences(a, b):
    """What differs between two versions, for a message: "90% instead of 80%"."""
    a, b = content(a), content(b)
    names = [("retention", "desired retention", "{:.1%}"), ("maxInterval", "maximum interval", "{} days"),
             ("minLearningSecs", "shortest learning delay", "{} s")]
    out = []
    if a.get("enabled") != b.get("enabled"):
        out.append("FSRS-7 " + ("on" if a.get("enabled") else "removed" if a.get("removed") else "off"))
    for key, name, form in names:
        if key in a and key in b and a[key] != b[key]:
            out.append(f"{name} {form.format(a[key])} instead of {form.format(b[key])}")
    if bool(a.get("risingRetention")) != bool(b.get("risingRetention")):
        out.append("retention that rises with stability " + ("on" if a.get("risingRetention") else "off"))
    if a.get("params") != b.get("params"):
        out.append("optimized parameters")
    if a.get("decks") != b.get("decks") or a.get("onlyListedDecks") != b.get("onlyListedDecks"):
        out.append("deck settings")
    return ", ".join(out) or "other settings"


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save(path, cfg):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    os.replace(path + ".tmp", path)
