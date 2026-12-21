import sys, types, json, subprocess, tempfile, os, time
from unittest import mock
ADDON = sys.argv[1]
# minimal aqt stub so the add-on module imports without a GUI
aqt = types.ModuleType("aqt"); aqt.mw = None
class Hooks:
    def __getattr__(self, n): return []
aqt.gui_hooks = Hooks()
ops = types.ModuleType("aqt.operations"); ops.CollectionOp = ops.QueryOp = object
qt = types.ModuleType("aqt.qt")
for n in "QAction QCheckBox QDialog QDialogButtonBox QInputDialog QLabel QMenu QPlainTextEdit QVBoxLayout".split(): setattr(qt, n, object)
utils = types.ModuleType("aqt.utils")
for n in "askUser showInfo showWarning tooltip".split(): setattr(utils, n, lambda *a, **k: None)
sys.modules.update({"aqt": aqt, "aqt.operations": ops, "aqt.qt": qt, "aqt.utils": utils})
pkg = types.ModuleType("fsrs7_sync"); pkg.__path__ = [ADDON]; sys.modules["fsrs7_sync"] = pkg
with mock.patch.dict(sys.modules):
    import importlib.util
    spec = importlib.util.spec_from_file_location("fsrs7_sync", os.path.join(ADDON, "__init__.py"), submodule_search_locations=[ADDON])
    A = importlib.util.module_from_spec(spec); sys.modules["fsrs7_sync"] = A
    class MW:  # enough for module import + install()
        class form:
            class menuTools:
                @staticmethod
                def addMenu(m): pass
    A_mw = MW()
    aqt.mw = A_mw
    qt.QMenu = lambda *a: types.SimpleNamespace(addAction=lambda *a: None)
    qt.QAction = lambda *a: types.SimpleNamespace(triggered=types.SimpleNamespace(connect=lambda f: None))
    spec.loader.exec_module(A)

from anki.collection import Collection
from google.protobuf.json_format import MessageToDict, ParseDict
from anki.scheduler_pb2 import SchedulingStates

d = tempfile.mkdtemp(); col = Collection(os.path.join(d, "c.anki2"))
A.mw = types.SimpleNamespace(col=col)
cfg = dict(A.DEFAULT_CONFIG); A.install(cfg)
script = col.get_config("cardStateCustomizer")
assert script.startswith(A.BEGIN)

m = col.models.by_name("Basic")
n = col.new_note(m); n["Front"] = "q"; col.add_note(n, 1)
cid = n.cards()[0].id

def answer(rating):
    card = col.get_card(cid); card.start_timer()
    states = col._backend.get_scheduling_states(cid); states.current.custom_data = card.custom_data
    js = MessageToDict(states, preserving_proto_field_name=False, always_print_fields_with_no_presence=True)
    cd = json.loads(states.current.custom_data or "{}")
    payload = {"states": js, "customData": {k: dict(cd) for k in ("again","hard","good","easy")},
               "ctx": {"deckName": "Default", "seed": cid % 1000}, "script": script}
    out = json.loads(subprocess.run(["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "runjs.js")], input=json.dumps(payload), capture_output=True, text=True, check=True).stdout)
    new = SchedulingStates(); ParseDict(out["states"], new)
    for k in ("again","hard","good","easy"):
        getattr(new, k).custom_data = json.dumps(out["customData"][k], separators=(",",":"))
    ans = col.sched.build_answer(card=card, states=new, rating=rating)
    col.sched.answer_card(ans)
    c = col.get_card(cid)
    ms = c.memory_state
    print(f"rating {rating}: type={c.type} queue={c.queue} ivl={c.ivl} due={c.due} "
          f"memS90={ms.stability if ms else None:.2f} cd={c.custom_data}")
    return c

from anki.scheduler.v3 import CardAnswer
answer(CardAnswer.GOOD)          # new -> FSRS-7 decides (graduates or short delay)
c = answer(CardAnswer.GOOD)
assert c.type == 2, "should have graduated by now"
c = answer(CardAnswer.AGAIN)     # lapse -> FSRS-7 relearn delay
assert c.type == 3 and c.lapses == 1
c = answer(CardAnswer.GOOD)

# rebuild + reschedule on the real collection (replays revlog written above)
out = A.rebuild_states(col, cfg, reschedule=True)
c2 = col.get_card(cid)
print("rebuild:", out.count, "cards, moved", out.moved, "->", c2.custom_data, "ivl", c2.ivl, "due", c2.due, "memS90 %.2f" % c2.memory_state.stability)
# optimizer path on real revlog (too little data, but exercise dataset building)
print("histories:", A.read_histories(col))
A.clear_states(col); assert "s7" not in (col.get_card(cid).custom_data or "")
A.uninstall(); assert A.BEGIN not in col.get_config("cardStateCustomizer")
print("E2E OK")
