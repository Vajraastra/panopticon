"""Offline topic workflow with synthetic images, model and private database."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.append(str(Path.cwd()))
import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication
from core.visual_topics import TopicIndex
from core.image_preview import _identity
from modules.pickler.module import PicklerModule
from modules.pickler.ui.view import _load_pickler_preview
from modules.pickler.ui.topics import TopicDialog, sample_paths


def wait(test):
    deadline = time.monotonic() + 8
    while not test():
        app.processEvents()
        time.sleep(.005)
        assert time.monotonic() < deadline, dialog.status.text()


if __name__ == "__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        engine = TopicIndex(root)
        engine.folder.mkdir(parents=True)
        (engine.folder / 'model.onnx').touch()
        (engine.folder / 'selected_tags.csv').write_text("name,category\nred,0\nblue,0\nhero,4\nrival,4\n")
        paths = [root / f"{i}.png" for i in range(4)]
        for i, path in enumerate(paths):
            Image.new("RGB", (40+i, 40), "red").save(path)
        engine.infer = lambda raw: np.array([.9,.1], dtype="<f2")
        module = PicklerModule()
        import json
        from types import SimpleNamespace
        lang = os.environ.get("PICKLER_TEST_LANG", "es")
        strings = json.loads((Path(__file__).resolve().parents[1]/"locales"/f"{lang}.json").read_bytes())
        module.on_load({"locale_manager":SimpleNamespace(tr=strings.get)})
        def help_for(key):
            return strings["tool.pickler.topic."+key]
        view = module.get_view()
        view._images = paths.copy()
        dialog = TopicDialog(view,tuple(paths),(paths[0],_identity(paths[0]),None),
                             _load_pickler_preview,True,engine)
        dialog.show()
        wait(lambda: dialog.ready)
        def decide(action, row=None):
            if row is None:
                row = dialog.hits.currentRow()
            tile = dialog.hits.item(row)
            dialog.hits.scrollToItem(tile)
            pos = dialog.hits.visualItemRect(tile).center()
            dialog.hits.customContextMenuRequested.emit(pos)
            assert dialog.menu.isVisible() and dialog.hits.currentRow() == row
            wait(action.isEnabled)
            assert Path(dialog.reviewed["path"]) == dialog.rows[dialog.current_index()][1]
            action.trigger()

        assert dialog.welcome.isVisible() and dialog.editor.isVisible() and dialog.zoom.isHidden()
        assert not dialog.edit.isVisible() and dialog.safe.isChecked()
        dialog.name.setText("test")
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows) == 3
        assert dialog.editor.isHidden() and dialog.zoom.isVisible() and dialog.edit.isVisible()
        dialog.edit.click()
        assert dialog.editor.isVisible()
        dialog.edit.click()
        assert dialog.editor.isHidden() and len(dialog.rows)==3
        wait(lambda: not dialog.hits.item(0).icon().isNull())
        assert not dialog.discard.isEnabled()
        dialog.vote(1, True)
        assert not view._staged
        dialog.safe.setChecked(False)
        decide(dialog.no, 1)
        wait(lambda: dialog.yes.isEnabled())
        assert paths[2] not in [r[1] for r in dialog.rows]
        decide(dialog.yes)
        wait(lambda: dialog.discard.isEnabled())
        decide(dialog.discard)
        wait(lambda: not dialog.job)
        assert len(view._staged)==1 and len(view._images)==3
        assert all(path.exists() for path in paths)
        view._undo()
        assert view._images == paths
        dialog.previous.setChecked(True)
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==3
        decide(dialog.no)
        wait(lambda: not dialog.job)
        names = tuple(range(10000))
        assert len(sample_paths(names,50)) == 50
        assert set(sample_paths(names,50)) <= set(sample_paths(names,200))
        assert sample_paths(names,0) == names
        bigger = []
        for i in range(65):
            path = root / f"more-{i}.png"
            Image.new("RGB", (100+i, 40), "blue").save(path)
            bigger.append(path)
        dialog.scope.insertItem(0,"50",50)
        dialog.scope.setCurrentIndex(0)
        dialog.paths = tuple(bigger)
        view._images = bigger.copy()
        assert dialog.name.isHidden()
        dialog.new_filter.click()
        assert not dialog.name.isHidden() and not dialog.name.text()
        assert not dialog.tags.text() and not dialog.previous.isChecked()
        assert not dialog.example.isChecked() and not dialog.rows
        dialog.name.setText("test")
        dialog.save_filter.click()
        assert not dialog.job and dialog.topics.currentIndex() == 0
        dialog.name.setText("blue")
        dialog.tags.setText("red")
        dialog.save_filter.click()
        wait(lambda: not dialog.job)
        assert dialog.topics.currentText()=="blue" and not dialog.rows
        dialog.topics.setCurrentIndex(1)
        assert dialog.name.text()=="test" and not dialog.tags.text()
        dialog.topics.setCurrentIndex(2)
        assert dialog.tags.text()=="red"
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==50 and dialog.hits.count()==12
        dialog.forward.click()
        wait(lambda: dialog.yes.isEnabled())
        assert Path(dialog.reviewed["path"]) == dialog.rows[12][1]
        dialog.cut.setValue(99)
        assert not dialog.rows and not dialog.yes.isEnabled()
        from unittest.mock import patch
        from core.visual_topics import boundary_examples
        near = [(x/100, None, str(x), None) for x in [90,51,51,50,49,48,20]]
        assert [r[2] for r in boundary_examples(near,50,{"50"},4)] == ["49","51","48","90"]
        assert len(boundary_examples(near,0,set())) == 6
        from core.visual_topics import evaluate
        # Multiplying a score such as 0.29 by 100 rounds below 29.
        scale = [(i/100, None, str(i), None) for i in range(101)]
        truth = {str(i):int(i>=55) for i in range(101)}
        for cutoff in range(101):
            _, mistakes = evaluate(scale,truth,cutoff)
            assert len(mistakes)==abs(cutoff-55)
        print("OK: inclusive minimum scores from 0 through 100")
        check = [(s,None,str(i),None) for i,s in enumerate((.5,.6,.2,.1,.9))]
        stats, bad = evaluate(check,{"0":1,"1":0,"2":1,"3":0},50)
        assert stats==dict(tp=1,tn=1,fp=1,fn=1,precision=.5,recall=.5)
        assert bad==check[1:3]
        assert evaluate(check,{},50)[0]["precision"] is None
        assert evaluate(check,{"3":0},50)[0]["recall"] is None
        assert dialog.audit.isVisible()
        assert help_for("classifier_tip") in dialog.learning.toolTip()
        assert help_for("training_need").format(p=12,n=12) in dialog.learning.toolTip()
        assert dialog.cut.toolTip()==help_for("lower_for_more_results_this_is")
        assert dialog.audit.toolTip()==help_for("audit_tip")
        dialog.audit.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==50 and not dialog.teach.isEnabled()
        assert dialog.rows==sorted(dialog.rows,key=lambda r:r[2])
        assert not dialog.discard.isEnabled() and not dialog.curate.isEnabled()
        assert "90" not in dialog.hits.item(0).text()
        assert dialog.yes.toolTip()==dialog.no.toolTip()==help_for("audit_label")
        assert help_for("audit_help") in dialog.hits.item(0).toolTip()
        assert not dialog.status.toolTip()
        digest = dialog.rows[0][2]
        dialog.vote(1,True)
        assert not dialog.job and not view._staged
        decide(dialog.yes)
        wait(lambda: dialog.yes.isEnabled())
        decide(dialog.no)
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.test_labels)==2 and "blue" not in engine.counts
        dialog.summary_btn.click()
        wait(lambda: dialog.yes.isEnabled())
        assert dialog.finished_test and len(dialog.rows)==1 and dialog.rows[0][2]==digest
        assert dialog.cut.isEnabled()
        assert dialog.cut.toolTip()==help_for("test_cut_tip")
        assert dialog.status.toolTip()==help_for("metrics_tip").format(tp=0,predicted=0,actual=1)
        assert help_for("miss_tip") in dialog.hits.item(0).toolTip()
        assert help_for("miss_tip") in dialog.image.toolTip()
        with patch.object(engine,"infer",side_effect=AssertionError("threshold requires no inference")):
            dialog.cut.setValue(0)
            assert len(dialog.rows)==1 and dialog.rows[0][2]!=digest
            assert help_for("false_alarm_tip") in dialog.hits.item(0).toolTip()
            assert dialog.status.toolTip()==help_for("metrics_tip").format(tp=1,predicted=2,actual=1)
            dialog.cut.setValue(99)
            wait(lambda: dialog.yes.isEnabled())
            assert dialog.rows[0][2]==digest and len(dialog.test_labels)==2
        decide(dialog.no)
        wait(lambda: not dialog.job)
        assert not dialog.rows and dialog.test_labels[digest]==0
        dialog.audit.click()
        assert not dialog.rows
        dialog.audit.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==48 and len(dialog.test_labels)==2
        dialog.audit.click()
        assert not dialog.rows and not view._staged
        from core.topic_evaluation import balanced
        with patch("modules.pickler.ui.topics.balanced",lambda rows,cut: balanced(rows,cut,20)):
            dialog.audit.click()
            wait(lambda: dialog.yes.isEnabled())
            assert len(dialog.test_rows)==20 and sum(map(len,dialog.test_strata))==50
            assert set(dialog.test_labels) <= {r[2] for r in dialog.test_rows}
            assert len(dialog.rows)==20-len(dialog.test_labels)
            assert not dialog.status.toolTip()
            dialog.audit.click()
        assert len(engine.evaluation("blue",dialog.pool+dialog.pool)[0])==50
        assert not engine.evaluation("other",dialog.pool)[1]
        print("OK: blind evaluation, confusion matrix, correction, resume, isolation")
        assert dialog.teach.isVisible()
        assert not dialog.status.toolTip()
        assert dialog.cut.toolTip()==help_for("lower_for_more_results_this_is")
        assert dialog.yes.toolTip()!=help_for("audit_label")
        with patch.object(engine,"infer",side_effect=AssertionError("cache only")):
            dialog.teach.click()
            wait(lambda: dialog.yes.isEnabled())
            assert help_for("learn_tile_tip") in dialog.hits.item(0).toolTip()
            assert len(dialog.rows)==12 and dialog.safe.isChecked() and not dialog.discard.isEnabled()
            assert all(row[0]*100 < 99 for row in dialog.rows)
            first = dialog.rows[0][2]
            dialog.vote(1,True)
            assert not view._staged and not dialog.job
            decide(dialog.yes)
            wait(lambda: dialog.yes.isEnabled())
            assert engine.counts["blue"] == (1,0,0)
            independent, saved_labels = engine.evaluation("blue",dialog.pool)
            assert first not in saved_labels and all(row[2] != first for row in independent)
            second = dialog.rows[0][2]
            decide(dialog.no)
            wait(lambda: dialog.yes.isEnabled())
            assert engine.counts["blue"] == (1,1,0)
            for _ in range(10):
                dialog.advance()
                wait(lambda: dialog.yes.isEnabled())
            assert len(dialog.rows)==12 and not dialog.deferred.intersection(row[2] for row in dialog.rows)
            dialog.teach.click()
            wait(lambda: not dialog.job)
            assert not dialog.rows and dialog.safe.isChecked() and not view._staged
            dialog.cut.setValue(0)
            assert len(dialog.rows)==48
            engine.vote("blue",first,None)
            engine.vote("blue",second,None)
        dialog.safe.setChecked(False)
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==50 and dialog.page==0
        print("OK: safe active review, below-cutoff results, deduplication and cached rounds")
        dialog.scope.setCurrentIndex(1)
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==65
        for _ in range(5):
            dialog.forward.click()
        wait(lambda: dialog.yes.isEnabled())
        assert dialog.hits.count()==5
        dialog.image.customContextMenuRequested.emit(dialog.image.rect().center())
        assert dialog.menu.isVisible()
        dialog.skip.trigger()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==64 and not view._staged
        chosen = dialog.rows[60][1]
        decide(dialog.discard)
        wait(lambda: not dialog.job)
        assert view._staged[0]["path"]==chosen
        view._undo()
        assert view._images==bigger
        from core.visual_search import basic_tags, library_images, suggest_tags
        assert basic_tags("Enfoque en pies sin zapatos",{"foot_focus","shoes"}) == ["foot_focus","except:shoes"]
        assert basic_tags("Hatsune Miku",{"hatsune_miku"},True) == ["hatsune_miku"]
        from unittest.mock import patch
        from types import SimpleNamespace
        def read(operation, limit, offset):
            assert operation == "search_files_paginated"
            return len(bigger), [(str(p),0) for p in bigger[offset:offset+limit]]
        view._service = SimpleNamespace(read=read)
        assert library_images(view._service,50,lambda:False)==sample_paths(tuple(bigger),50)
        assert library_images(view._service,0,lambda:True) is None
        dialog.new_filter.click()
        dialog.kind.setCurrentIndex(1)
        dialog.name.setText("hero profile")
        dialog.library.click()
        assert dialog.safe.isChecked() and not dialog.safe.isEnabled()
        assert dialog.names == ["hero","rival"]
        with patch("core.ai.local_llm.settings", return_value={"model":""}), patch("core.visual_search.requests.Session") as session:
            inventory = session.return_value.__enter__.return_value.get.return_value
            inventory.json.return_value = {"models":[{"type":"llm","loaded_instances":[{"id":"test"}]}]}
            response = session.return_value.__enter__.return_value.post.return_value
            response.json.return_value = {"output":[{"type":"message","content":
                '{"include":["hero","unknown"],"exclude":["rival"]}'}]}
            suggested = suggest_tags("hero without rival",dialog.names,True)
            assert suggested == (["hero","except:rival"],["unknown"])
            dialog.suggested(suggested)
            response.json.return_value = {"output":[{"type":"message","content":
                '{"include":["foot_focus","barefoot"],"exclude":["shoes"]}'}]}
            assert suggest_tags("focus",{"foot_focus","barefoot","shoes"}) == (
                ["foot_focus","except:shoes"], ["barefoot"])
        engine.infer = lambda raw: np.array([.01,.3,.95,.1 if Path(raw.name) != bigger[0] else .9],dtype="<f2")
        dialog.scope.setCurrentIndex(dialog.scope.count()-1)
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==64 and dialog.total==65
        assert bigger[0] not in [r[1] for r in dialog.rows]
        dialog.vote(1,True)
        assert not view._staged and not dialog.job
        decide(dialog.yes)
        wait(lambda: not dialog.job)
        dialog.topics.setCurrentIndex(1)
        assert dialog.kind.currentIndex()==0
        dialog.topics.setCurrentIndex(3)
        assert dialog.kind.currentIndex()==1 and not dialog.kind.isEnabled()
        assert dialog.tags.text()=="hero, except:rival"
        dialog.block.click()
        wait(lambda: not dialog.job)
        assert "hero profile" in engine.blocked and dialog.block.isChecked()
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert len(dialog.rows)==64 and dialog.rows[0][0]==1.0
        dialog.condition.setCurrentIndex(dialog.condition.findData("blue"))
        dialog.go.click()
        wait(lambda: not dialog.job)
        assert [r[1] for r in dialog.rows] == [chosen]
        dialog.condition.setCurrentIndex(0)
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        assert not dialog.discard_only.isEnabled()
        dialog.library.setChecked(False)
        dialog.scope.setCurrentIndex(dialog.scope.count()-1)
        dialog.safe.setChecked(False)
        dialog.go.click()
        wait(lambda: dialog.discard_only.isEnabled())
        with patch.object(engine, "vote", side_effect=AssertionError("unexpected vote")):
            decide(dialog.discard_only, 1)
        assert len(view._staged)==1 and not dialog.job
        dialog.curate.click()
        assert not dialog.handoff
        view._undo()
        dialog.library.setChecked(True)
        dialog.scope.setCurrentIndex(dialog.scope.count()-1)
        dialog.go.click()
        wait(lambda: dialog.yes.isEnabled())
        known = {row[2] for row in dialog.rows if row[0]==1.0}
        assert known
        dialog.teach.click()
        wait(lambda: dialog.yes.isEnabled())
        assert not known.intersection(r[2] for r in dialog.rows)
        assert not dialog.curate.isEnabled() and not dialog.discard_only.isEnabled()
        dialog.open_results()
        assert not dialog.handoff and not view._staged
        dialog.teach.click()
        wait(lambda: dialog.yes.isEnabled())
        assert known <= {row[2] for row in dialog.rows}
        expected = tuple(r[1] for r in dialog.rows)
        dialog.curate.click()
        assert dialog.handoff == expected and len(expected)==64 and not view._staged
        wait(lambda: not dialog.isVisible())
        dialog = TopicDialog(view,(),None,_load_pickler_preview,False,engine)
        dialog.show()
        wait(lambda: dialog.ready)
        assert dialog.library.isChecked() and not dialog.library.isEnabled()
        assert dialog.scope.currentData() == 50
        dialog.reject()
        wait(lambda: not dialog.isVisible())
        view.shutdown()
        wait(view.shutdown_ready)
        engine = TopicIndex(root)
        assert "test" in [r[0] for r in engine.setup()[0]]
        assert "hero profile" in engine.profiles and "hero profile" in engine.blocked
        assert len(engine.scan(("other",["blue"],"",5),bigger,None,lambda:False,
            lambda *args:None)[0])==1
        assert engine.ignored == 64
        engine.set_blocked("hero profile",False)
        assert len(engine.scan(("other",["blue"],"",5),bigger,None,lambda:False,
            lambda *args:None)[0])==65
        assert len(engine.scan(("hero profile",[],"",35),bigger,None,lambda:False,
            lambda *args:None,character=True)[0])==65
        print("OK: character profiles, library scope, suggestions, exceptions and guarded votes")
        result = engine.scan(("test",[], "",0),paths,None,lambda:False,lambda *args:None)
        assert result == ([],0,4), result
        animation = root / "motion.gif"
        frames = [Image.new("RGB",(64,32),c) for c in ("red","green","blue")]
        frames[0].save(animation,save_all=True,append_images=frames[1:],duration=100)
        large = root / "large.jpg"
        Image.new("RGB",(9000,5000),"blue").save(large)
        broken = root / "broken.png"
        broken.write_bytes(b"invalid")
        calls = []
        def predict(batch):
            assert batch.shape==(1,448,448,3)
            calls.append(batch[0,224,224].copy())
            return np.array([batch[0,224,224,2]/255,batch[0,224,224,0]/255],dtype="<f2")
        engine.predict = predict
        def analyze():
            return engine.scan(("motion",["blue"],"",50),[animation,large,broken],None,
                               lambda:False,lambda *args:None)
        hits,errors,_ = analyze()
        assert [hit[1] for hit in hits] == [large] and errors==1 and engine.issues[0][0]==broken
        assert len(calls)==2 and animation in engine.samples
        assert calls[0][2]>240 and calls[1][0]>240
        from modules.pickler.ui.topics import sampled_preview
        from threading import Event
        strip=sampled_preview(str(animation),None,Event(),None,engine.samples)
        assert strip["image"].height()==32
        assert strip["image"].pixelColor(20,16).red()>240
        analyze()
        assert len(calls)==2 and animation in engine.samples
        print("OK: first GIF frame only, normalization, cache, report, sampled preview")
        cfg = ("contrast",["red"],"",50)
        pool,_,_ = engine.scan(cfg,[animation,large],None,lambda:False,lambda *a:None,collect_all=True)
        assert len(pool)==2
        first, second = pool
        engine.vote("contrast",first[2],1)
        # A new digest with the same cached red features must react to a corrected vote.
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(engine.database)) as db, db:
            db.execute("INSERT INTO features SELECT version,'another',vector FROM features WHERE sha=? AND version=?",
                       (first[2],engine.general_version))
        other = (0.,animation,"another",first[3])
        higher,_ = engine.review_round(cfg,[other],set(),lambda:False)
        engine.vote("contrast",first[2],0)
        lower,_ = engine.review_round(cfg,[other],set(),lambda:False)
        assert higher[0][0] > lower[0][0] and engine.counts["contrast"] == (0,1,0)
        assert engine.review_round(cfg,[other],set(),lambda:True) is None
        engine.vote("contrast","legacy",1)
        assert engine.counts["contrast"] == (1,1,1)
        print("OK: cached score changes, correction, cancellation, pending features")
        print("OK: topic, votes, staged discard, undo, cache and persistence")
