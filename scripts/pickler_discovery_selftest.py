"""Synthetic discovery, real Qt widgets, private cache. No user models or library."""
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication
from core.topic_discovery import Recurring, discover
from core.visual_topics import TopicIndex
from modules.pickler.module import PicklerModule
from modules.pickler.ui.topics import TopicDialog
from modules.pickler.ui.view import _load_pickler_preview


def wait(check):
    end = time.monotonic()+10
    while not check():
        app.processEvents()
        time.sleep(.005)
        assert time.monotonic()<end
    app.processEvents()


def test(root,lang):
    strings = json.loads((Path(__file__).resolve().parents[1]/"locales"/f"{lang}.json").read_bytes())
    index = TopicIndex(root)
    index.folder.mkdir(parents=True)
    (index.folder/"model.onnx").touch()
    (index.folder/"selected_tags.csv").write_text(
        "name,category\nblue_hair,0\nribbon,0\nsolo,0\nrare,0\nhero,4\n")
    paths = []
    for i in range(5):
        p = root/f"{i}.png"
        Image.new("RGB",(40+i,32),"blue").save(p)
        paths.append(p)
    copy = root/"copy.png"
    copy.write_bytes(paths[0].read_bytes())
    broken = root/"broken.png"
    broken.write_bytes(b"invalid")
    paths.extend([copy,broken])
    index.setup()
    calls = []
    def infer(stream):
        if stream.name == str(broken):
            raise ValueError("damaged")
        i = int(Path(stream.name).stem)
        calls.append(i)
        result = [.9-i*.2,.8 if i<2 else .01,.95,.7 if i==4 else .02]
        if index.character:
            result.append(float(i==0))
        return np.array(result,dtype="<f2")
    index.infer = infer
    run = lambda:discover(index,paths,lambda:False,lambda *a:None)
    assert discover(index,paths,lambda:True,lambda *a:None) is None
    report = run()
    assert (report.unique,report.duplicates,report.failed)==(5,1,1)
    assert [(r.tag,r.count) for r in report.themes]==[("blue_hair",3),("ribbon",2),("solo",5)]
    assert report.themes[0].related[0]=="ribbon"
    assert [v[1] for v in report.themes[0].examples]==paths[:3]
    assert run()==report and len(calls)==5
    assert not discover(index,[paths[0],copy],lambda:False,lambda *a:None).themes
    cancelled = []
    assert discover(index,paths,lambda:bool(cancelled),
                    lambda i,*a:cancelled.append(i) if i==2 else None) is None
    assert run()==report
    with closing(index.open()) as db,db:
        db.execute("INSERT INTO topics VALUES('test','[\"hero\"]','',50)")
        db.execute("INSERT INTO character_filters VALUES('test')")
    index.profiles.add("test")
    index.set_blocked("test",True)
    blocked=run()
    assert blocked.blocked==1 and blocked.unique==4 and blocked.duplicates==1
    assert all(v[1]!=paths[0] for row in blocked.themes for v in row.examples)
    assert all(row.tag not in {"hero","ribbon"} for row in blocked.themes)
    index.set_blocked("test",False)
    def read(op,limit,offset):
        return len(paths),[(str(p),0) for p in paths[offset:offset+limit]]
    mod=PicklerModule()
    mod.on_load(dict(locale_manager=SimpleNamespace(tr=strings.get)))
    view=mod.get_view()
    view._service=SimpleNamespace(read=read)
    dlg=TopicDialog(view,tuple(paths),None,_load_pickler_preview,False,index)
    dlg.show()
    wait(lambda:dlg.ready)
    def open_browser():
        dlg.discover_btn.click()
        wait(lambda:dlg.discovery_dialog is not None)
        browser=dlg.discovery_dialog
        assert browser.isVisible()
        assert browser.listing.count()==3
        for w,key in [(dlg.discover_btn,"discover_tip"),(browser.listing,"discover_list_tip"),
                      (browser.query,"discover_find_tip"),(browser.back,"discover_back_tip"),
                      (browser.use,"discover_use_tip"),(browser.headline,"discover_count_tip"),
                      (browser.related,"discover_related_tip")]:
            assert w.toolTip()==strings["tool.pickler.topic."+key]
        return browser
    dlg.kind.setCurrentIndex(1)
    assert not dlg.discover_btn.isVisible()
    dlg.kind.setCurrentIndex(0)
    dlg.discover_btn.click()
    dlg.stop.click()
    wait(lambda:not dlg.job)
    assert dlg.discovery_dialog is None
    assert dlg.status.text()==strings["tool.pickler.topic.discover_cancel"]
    from dataclasses import replace
    many = tuple(replace(report.themes[0],tag=f"sample_{i}") for i in range(50))
    dlg.discovery_cancelled = False
    dlg.discovered(replace(report,themes=many))
    expanded=dlg.discovery_dialog
    assert expanded.listing.count()==20 and expanded.show_all.isVisible()
    assert expanded.show_all.toolTip()==strings["tool.pickler.topic.discover_all_tip"]
    expanded.query.setText("sample 49")
    assert expanded.listing.count()==1 and not expanded.show_all.isEnabled()
    expanded.query.clear()
    expanded.show_all.click()
    assert expanded.listing.count()==50
    expanded.back.click()
    wait(lambda:dlg.discovery_dialog is None)
    dlg.name.setText("draft")
    dlg.tags.setText("rare")
    browser=open_browser()
    browser.query.setText("unknown")
    assert not browser.use.isEnabled()
    browser.query.setText("blue hair")
    wait(lambda:all(not w.pixmap().isNull() for w in browser.images))
    assert browser.listing.count()==1 and "ribbon" in browser.related.text()
    browser.back.click()
    wait(lambda:dlg.discovery_dialog is None)
    assert dlg.name.text()=="draft" and dlg.tags.text()=="rare"
    dlg.library.setChecked(True)
    browser=open_browser()
    browser.use.click()
    wait(lambda:dlg.discovery_dialog is None)
    assert dlg.tags.text()=="rare, blue_hair" and dlg.name.text()=="draft"
    assert not view._staged
    with closing(index.open()) as db:
        assert db.execute("SELECT name FROM topics").fetchall()==[("test",)]
        assert not db.execute("SELECT * FROM examples").fetchall()
        assert not db.execute("SELECT * FROM evaluation_labels").fetchall()
    dlg.tags.setText("except:blue_hair")
    browser=open_browser()
    browser.use.click()
    wait(lambda:dlg.discovery_dialog is None)
    assert dlg.tags.text()=="except:blue_hair"
    assert dlg.status.text()==strings["tool.pickler.topic.discover_excluded"].format(tag="blue_hair")
    open_browser()
    dlg.reject()
    wait(lambda:not dlg.isVisible())
    view._service=None
    view.shutdown()
    wait(view.shutdown_ready)
    print("OK",lang,"discovery, cache, duplicate, block, library, previews, tooltips, draft and close")


if __name__=="__main__":
    app=QApplication([])
    # Thousands of summaries with no full model or original images retained.
    recurring=Recurring(["sky","sea","sand","solo"])
    for i in range(10000):
        scores=np.array([i%2, i%2, i%3==1, 1.],dtype=np.float32)
        recurring.add(scores,Path(str(i)),(i,))
    assert recurring.finish(lambda:True) is None
    themes=recurring.finish(lambda:False)
    assert [t.count for t in themes]==[5000,5000,3333,10000]
    assert all(len(t.examples)==3 for t in themes)
    assert themes[0].related[0]=="sky"
    print("OK: 10000 synthetic summaries, association ranking and cancellation")
    for lang in ("es","en"):
        with tempfile.TemporaryDirectory() as folder:
            test(Path(folder),lang)
