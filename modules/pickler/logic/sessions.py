"""Local review checkpoints. Never serialize commands, transfer receipts or thumbnails."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from core.file_transfers import load_images
from .variants import Variant, _identity, unchanged


def _db(path):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(path,timeout=3)
    db.execute("""CREATE TABLE IF NOT EXISTS checkpoints(
        id INTEGER PRIMARY KEY, saved TEXT, title TEXT, n INTEGER, marks INTEGER, payload TEXT)""")
    return db


def entries(path):
    with closing(_db(path)) as db:
        return list(db.execute("SELECT id,saved,title,n,marks FROM checkpoints ORDER BY id DESC"))


def save(path, snapshot, stop):
    paths, index, folder, marks, state = snapshot
    if not paths:
        raise ValueError("empty_review")
    positions = {p:i for i,p in enumerate(paths)}
    refs = {}
    for group in state.get("groups",()):
        for item in group:
            refs[item.path] = item
    for mode,item in marks.values():
        refs[item.path] = item
    files = []
    for p in paths:
        if stop():
            raise InterruptedError("pickler_cancelled")
        item = refs.get(p)
        if item is None:
            try:
                item = Variant(p,_identity(p),_identity(p.with_suffix(".txt")))
            except OSError:
                item = Variant(p,None,None)
        files.append([str(p),item.identity,item.caption])
    groups = [[positions[v.path] for v in group if v.path in positions]
              for group in state.get("groups",())]
    flags = [[positions[p],mode] for p,(mode,_) in marks.items() if p in positions]
    data = dict(version=1,files=files,index=index,folder=str(folder) if folder else None,
                groups=groups,flags=flags,ui={k:v for k,v in state.items() if k!="groups"})
    label = (folder or paths[0].parent).name or str(paths[0].parent)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload = json.dumps(data,ensure_ascii=False,separators=(",",":"))
    if stop():
        raise InterruptedError("pickler_cancelled")
    with closing(_db(path)) as db, db:
        db.execute("INSERT INTO checkpoints(saved,title,n,marks,payload) VALUES(?,?,?,?,?)",
                   (stamp,label,len(paths),len(flags),payload))
    return stamp


def resume(path, key, event):
    with closing(_db(path)) as db:
        row = db.execute("SELECT payload FROM checkpoints WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("unknown_review")
    data = json.loads(row[0])
    if data["version"] != 1:
        raise ValueError("review_version")
    raw = data["files"]
    result = load_images([r[0] for r in raw],event,archives=True)
    if len(result["images"]) != len(raw):
        raise ValueError("invalid_review")
    valid = {}
    for i,p in enumerate(result["images"]):
        if event.is_set():
            raise InterruptedError("pickler_cancelled")
        if not p.is_absolute() or not raw[i][1]:
            continue
        item = Variant(p,tuple(raw[i][1]),tuple(raw[i][2]) if raw[i][2] else None)
        try:
            if unchanged(item):
                valid[i] = item
        except OSError:
            continue
    if not valid:
        raise ValueError("empty_review")
    result["images"] = [v.path for v in valid.values()]
    folder = Path(data["folder"]) if data["folder"] else None
    if folder and folder.is_absolute() and all(p.is_relative_to(folder) for p in result["images"]):
        result["folder"] = folder
    result["index"] = min(sum(i<data["index"] for i in valid),len(valid)-1)
    result["skipped"] = len(raw)-len(valid)
    result["flags"] = {valid[i].path:(mode,valid[i]) for i,mode in data["flags"]
                       if i in valid and mode in ("protect","move","discard")}
    ui = data["ui"]
    if ui:
        groups = []
        selected = 0
        for i,indices in enumerate(data["groups"]):
            group = [valid[j] for j in indices if j in valid]
            if i < ui["group"]:
                selected += bool(group)
            if group:
                groups.append(group)
        ui["groups"] = groups
        ui["group"] = min(selected,max(0,len(groups)-1))
    result["variants"] = ui
    return result
