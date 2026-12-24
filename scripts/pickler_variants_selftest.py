"""Isolated variant grouping and Pickler batch decision tests."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw
from PySide6.QtWidgets import QApplication, QMenu
from modules.pickler.module import PicklerModule
from modules.pickler.ui.variants import VariantDialog
from modules.pickler.logic.variants import find_sets


def wait():
    end=time.monotonic()+10
    while dialog.job or (dialog.exiting and dialog.isVisible()):
        app.processEvents()
        time.sleep(.005)
        assert time.monotonic()<end,dialog.status.text()
    app.processEvents()


if __name__=="__main__":
    app=QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory)
        paths=[]
        for i in range(6):
            pic=Image.new("RGB",(400,500),"ivory")
            draw=ImageDraw.Draw(pic)
            if i<3:
                draw.ellipse((51,40,350,340),"tan","black",6)
                draw.rectangle((106,330,306,480),"navy")
                draw.ellipse((125,134,164,170),"black")
                draw.ellipse((245,134,284,170),"black")
                draw.arc((172,208,253,256),i*45,180+i*45,"red",6)
            elif i<5:
                draw.polygon([(180,30),(20,370),(360,420)],"teal")
                draw.ellipse((125,134,164,170),"blue" if i==3 else "orange")
            else:
                draw.rectangle((10,60,300,310),"navy")
            p=root/f"img-{i}.png"
            pic.save(p)
            paths.append(p)
        broken=root/"unreadable.png"
        broken.write_bytes(b"not an image")
        groups, skipped=find_sets(paths+[broken],False,lambda:False,lambda *a:None)
        assert [[v.path for v in g] for g in groups]==[paths[:3],paths[3:5]]
        assert skipped==[broken]
        assert find_sets(paths,False,lambda:True,lambda *a:None) is None
        module=PicklerModule()
        module.on_load({"pickler_sessions_path":root/"sessions.db"})
        view=module.get_view()
        view._images=paths.copy()
        dialog=VariantDialog(view,tuple(paths))
        dialog.show()
        assert dialog.welcome.isVisible() and dialog.toolbar.isHidden() and dialog.navigation.isHidden()
        dialog.scan.click()
        wait()
        assert not dialog.welcome.isVisible() and dialog.toolbar.isVisible() and dialog.navigation.isVisible()
        assert dialog.clear_mode.isHidden() and dialog.prepare.isHidden()
        assert dialog.ready and len(dialog.groups)==2 and dialog.hits.count()==3
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt, QPoint
        def tick(i):
            tile=dialog.hits.item(i)
            dialog.hits.scrollToItem(tile)
            app.processEvents()
            r=dialog.hits.visualItemRect(tile)
            QTest.mouseClick(dialog.hits.viewport(),Qt.LeftButton,pos=QPoint(r.left()+26,r.bottom()-25))
        ticket=dialog.ticket
        tick(1)
        assert dialog.ticket==ticket and view.variant_locked(paths[1])
        view.stage_topic(paths[1],dict(path=paths[1]))
        assert not view._staged
        dialog.large.setChecked(False)
        dialog.zoom.setValue(410)
        assert dialog.hits.gridSize().width()==436 and dialog.image.isHidden()
        dialog.large.setChecked(True)
        dialog.zoom.setValue(300)
        dialog.buttons["move"].click()
        assert dialog.hits.item(1).checkState()==Qt.Unchecked
        tick(0)
        dialog.buttons["discard"].click()
        tick(2)
        dialog.request_marks([0,1,2])
        assert [v.path for v in dialog.pending]==[paths[2]]
        dialog.cancel_mark.click()
        dialog.forward.click()
        wait()
        tick(1)
        from modules.pickler.logic.sessions import entries, resume
        from threading import Event
        view._index=3
        dialog.zoom.setValue(380)
        dialog.show_member(1)
        dialog.save_session.click()
        wait()
        key = entries(view._review_path)[0][0]
        checkpoint = resume(view._review_path,key,Event())
        assert checkpoint["index"]==3 and checkpoint["images"]==paths
        assert checkpoint["flags"]==view._variant_marks and len(checkpoint["flags"])==4
        assert checkpoint["variants"]["group"]==1 and checkpoint["variants"]["zoom"]==380
        assert not view._staged
        dialog.reject()
        wait()
        view._variant_state={}
        view._variant_marks.clear()
        from PySide6.QtCore import QTimer
        def choose_last():
            if view._topic_dialog is not None:
                view._topic_dialog.accept()
            elif view._worker:
                QTimer.singleShot(20,choose_last)
        QTimer.singleShot(20,choose_last)
        view._list_reviews.trigger()
        deadline=time.monotonic()+8
        while view._worker:
            app.processEvents()
            time.sleep(.005)
            assert time.monotonic()<deadline
        assert view._index==3 and len(view._variant_marks)==4 and not view._staged
        assert view._save_review.isEnabled()
        view._save_review.trigger()
        while view._worker:
            app.processEvents()
            time.sleep(.005)
            assert time.monotonic()<deadline
        assert len(entries(view._review_path))==2 and not view._staged
        dialog=VariantDialog(view,tuple(view._images))
        dialog.show()
        wait()
        assert dialog.mode=="discard" and dialog.picker.currentIndex()==1 and dialog.hits.currentRow()==1
        assert dialog.hits.item(1).checkState()==Qt.Checked
        dialog.back.click()
        wait()
        assert dialog.hits.item(2).checkState()==Qt.Checked and len(dialog.marked())==2
        dialog.buttons["move"].click()
        assert dialog.hits.item(0).checkState()==Qt.Checked and dialog.hits.item(2).checkState()==Qt.Unchecked
        dialog.prepare.click()
        dialog.confirm.click()
        wait()
        assert view._pending_counts["move"]==1 and view._staged[-1]["destination"]==root/"picked"
        dialog.undo.click()
        wait()
        assert view._images==paths and view._pending_counts["move"]==0
        tick(0)
        dialog.buttons["discard"].click()
        dialog.prepare.click()
        dialog.confirm.click()
        wait()
        assert view._images==[paths[i] for i in (0,1,3,5)] and view.variant_locked(paths[1])
        dialog.undo.click()
        wait()
        assert view._images==paths and len(dialog.marked())==2
        dialog.clear_mode.click()
        dialog.confirm.click()
        assert not dialog.marked() and view.variant_locked(paths[1])
        dialog.buttons["protect"].click()
        assert dialog.hits.item(1).checkState()==Qt.Checked
        tick(1)
        assert not view.variant_locked(paths[1])
        dialog.buttons["discard"].click()
        for i in (0,2):
            tick(i)
        dialog.hits.scrollToItem(dialog.hits.item(0))
        app.processEvents()
        dialog.context_menu(dialog.hits.visualItemRect(dialog.hits.item(0)).center())
        menu=next(m for m in dialog.findChildren(QMenu) if m.isVisible())
        menu.actions()[1].trigger()
        menu.close()
        assert len(dialog.pending)==2 and not view._staged
        dialog.cancel_mark.click()
        assert not view._staged
        dialog.request_marks([0,2])
        dialog.confirm.click()
        wait()
        assert view._images==[paths[1]]+paths[3:] and view._pending_counts["discard"]==2
        dialog.undo.click()
        wait()
        assert view._images==paths and not view._staged
        dialog.request_marks([0,1,2])
        dialog.confirm.click()
        wait()
        assert view._images==paths[3:] and dialog.hits.count()==2
        dialog.undo.click()
        wait()
        assert view._images==paths and view._pending_counts["discard"]==0
        dialog.request_marks([0,1,2])
        paths[1].with_suffix(".txt").write_text("changed")
        dialog.confirm.click()
        wait()
        assert not view._staged and view._images==paths
        assert all(p.exists() for p in paths)
        checkpoint=resume(view._review_path,key,Event())
        assert checkpoint["skipped"]==1 and paths[1] not in checkpoint["flags"]
        assert paths[1] not in checkpoint["images"] and checkpoint["index"]==2
        print("OK: session save, reopen, group, position, flags, caption changes")
        dialog.reject()
        wait()
        view.shutdown()
        while not view.shutdown_ready():
            app.processEvents()
        print("OK: groups, selection, whole set, cancellation, batch undo, caption change")
