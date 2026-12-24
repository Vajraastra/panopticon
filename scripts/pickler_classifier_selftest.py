"""Independent synthetic filters, no model downloads, GPU or user database."""
from contextlib import closing
from PIL import Image
from unittest.mock import patch
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np

from core.visual_topics import TopicIndex


def fixture(index, name, character):
    version = index.general_version + (":character-v1" if character else "")
    vectors = []
    with closing(index.open()) as db, db:
        if character:
            db.execute("INSERT INTO character_filters VALUES(?)", (name,))
            index.profiles.add(name)
        for label in (0,1):
            for i in range(16):
                # Distinct samples in two clusters per class. The tag alone is constant.
                x = [0.48, .01+i*.001, .02, .02, .02, .02]
                x[2 + i%2] = .93
                x[4 + (i%2 ^ label)] = .93
                if character:
                    x.append(.15)
                v = np.asarray(x, dtype="<f2")
                digest = f"{name}-{label}-{i:02d}"
                db.execute("INSERT INTO features VALUES(?,?,?)",(version,digest,v.tobytes()))
                db.execute("INSERT INTO examples VALUES(?,?,?)",(name,digest,label))
                vectors.append(v)
        db.execute("INSERT INTO topics VALUES(?,?,?,?)",
                   (name,'["hero"]' if character else '["marker"]',"",50))
    return vectors


def test(folder):
    index = TopicIndex(folder)
    index.folder.mkdir(parents=True)
    (index.folder / "model.onnx").touch()
    (index.folder / "selected_tags.csv").write_text(
        "name,category\nmarker,0\nother,0\na_hair,0\nb_hair,0\nc_hair,0\nd_hair,0\nhero,4\n")
    index.setup()
    for character, name in enumerate(("topic","person")):
        vectors = fixture(index, name, character)
        with closing(index.open()) as db:
            match = index._condition(db,name,bool(character))
            report = index.evaluations[name]
            print(name,report)
            assert report.state=="active" and report.learned > report.baseline
            for label, example in enumerate((vectors[0],vectors[-1])):
                fresh = example.astype(np.float32)
                fresh[1] = .029
                assert bool(match("unseen",fresh)) == bool(label)
            assert not match(name+"-0-00",vectors[-1])
            assert match(name+"-1-00",vectors[0])
            assert index._condition(db,name,bool(character))
            assert report == index.evaluations[name]
        paths = [folder / f"{name}-{i}.png" for i in (0,1)]
        for i,path in enumerate(paths):
            Image.new("RGB",(32+i,32+character),"blue").save(path)
        cfg = (name, ["hero" if character else "marker"], "", 50)
        with patch.object(index,"infer",side_effect=[vectors[0],vectors[-1]]):
            pool,failed,_ = index.scan(cfg,paths,None,lambda:False,lambda *args:None,
                                       collect_all=True, character=bool(character))
        assert not failed and [r[1] for r in pool if r[0]>=.5]==[paths[1]]
        updated,batch = index.review_round(cfg,pool,set(),lambda:False)
        assert updated==pool and len(batch)==2
        assert index.evaluations[name].state=="active"
        assert index.review_round(cfg,pool,set(),lambda:True) is None
    # A corrected vote conflicting with identical features excludes that pattern.
    with closing(index.open()) as db, db:
        db.execute("INSERT INTO features SELECT version,'copy',vector FROM features WHERE sha='topic-1-00'")
        db.execute("INSERT INTO examples VALUES('topic','copy',0)")
        index._condition(db,"topic",False)
        assert index.evaluations["topic"].positive == 15
        for i in range(1,6):
            db.execute("DELETE FROM examples WHERE sha=?", (f"topic-1-{i:02d}",))
        index._condition(db,"topic",False)
        assert index.evaluations["topic"].state == "collect"
        assert index.evaluations["person"].state == "active"
    # When the base classifier already separates perfectly, never replace it.
    vectors = fixture(index,"easy",False)
    with closing(index.open()) as db, db:
        for i,vector in enumerate(vectors):
            vector[0] = .99 if i>=16 else .01
            db.execute("UPDATE features SET vector=? WHERE sha=?",
                       (vector.tobytes(), f"easy-{i//16}-{i%16:02d}"))
        index._condition(db,"easy",False)
        r = index.evaluations["easy"]
        assert r.state=="baseline" and r.baseline==1.
    print("OK: distinct features, conflict, vote correction, fallback, isolation")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        test(Path(folder))
