"""Local topic ranking. The index is independent of Native file identities."""
import csv
import io
import hashlib
import os
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
from PIL import Image

from core.visual_search import character_weights
from core import topic_classifier
from core.ai.onnx_process import OnnxProcess
from core.paths import ProjectPaths
from core.wd_input import wd_input


def reduced_frame(image, edge):
    if image.width * image.height > 100_000_000 or max(image.size) > 32768:
        raise ValueError(f"image_limit {image.width}x{image.height}")
    if image.format == "JPEG" and max(image.size) > 2048:
        image.draft("RGB", (edge, edge))
    if max(image.size) > 2048:
        if image.mode not in ("RGB","RGBA","L"):
            scale = max(image.size)/(edge*2)
            if scale > 1:
                return image.resize(tuple(max(1, round(x/scale)) for x in image.size))
        factor = max(1, max(image.size) // (edge * 2))
        if factor > 1 and image.mode in ("RGB", "RGBA", "L"):
            return image.reduce(factor)
    return image


class TopicIndex:
    def __init__(self, root=None):
        root = Path(root or ProjectPaths.root())
        self.folder = root / "models/wd_tagger/eva02-large-v3"
        self.database = root / "data/visual_topics.db"
        self.blocked = set()
        self.session = None
        self.issues = []
        self.samples = {}
        self.stopping = lambda: False
        self.counts = {}
        self.evaluations = {}

    def open(self):
        self.database.parent.mkdir(exist_ok=True)
        db = sqlite3.connect(self.database)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS topics(
                name TEXT PRIMARY KEY, tags TEXT, note TEXT, cutoff INTEGER);
            CREATE TABLE IF NOT EXISTS blocked_characters(name TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS character_filters(name TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS examples(
                name TEXT, sha TEXT, vote INTEGER, PRIMARY KEY(name,sha));
            CREATE TABLE IF NOT EXISTS evaluation_labels(
                name TEXT, sha TEXT, label INTEGER NOT NULL CHECK(label IN (0,1)),
                PRIMARY KEY(name,sha));
            CREATE TABLE IF NOT EXISTS sampling(
                version TEXT, sha TEXT, frames TEXT, total INTEGER, PRIMARY KEY(version,sha));
            CREATE TABLE IF NOT EXISTS features(
                version TEXT, sha TEXT, vector BLOB, PRIMARY KEY(version,sha));
        """)
        return db

    def setup(self):
        model = self.folder / "model.onnx"
        labels = (self.folder / "selected_tags.csv").read_bytes()
        rows = list(csv.DictReader(io.StringIO(labels.decode("utf-8-sig"))))
        self.indices = [i for i, row in enumerate(rows) if row["category"] == "0"]
        self.names = [rows[i]["name"] for i in self.indices]
        self.character_indices = [i for i, row in enumerate(rows) if row["category"] == "4"]
        self.characters = [rows[i]["name"] for i in self.character_indices]
        self.weights = character_weights(self.names, self.characters)
        self.character = False
        self.size = len(rows)
        stat = model.stat()
        self.version = f"wd-first-frame-v2:{stat.st_size}:{stat.st_mtime_ns}:{hashlib.sha256(labels).hexdigest()}"
        with closing(self.open()) as db:
            self.blocked = {row[0] for row in db.execute("SELECT name FROM blocked_characters")}
            self.general_version = self.version
            self.profiles = {row[0] for row in db.execute("SELECT name FROM character_filters")}
            self._counts(db)
            return list(db.execute("SELECT * FROM topics ORDER BY name COLLATE NOCASE")), self.names

    def _counts(self, db, name=None):
        # Count by digest, including saved feedback from older feature versions.
        if name is None:
            self.counts.clear()
        else:
            self.counts.pop(name, None)
        for key, pos, neg, missing in db.execute("""
            SELECT e.name, SUM(e.vote), COUNT(*) - SUM(e.vote), SUM(f.sha IS NULL)
            FROM examples e LEFT JOIN character_filters c ON c.name=e.name
            LEFT JOIN features f ON f.sha=e.sha AND f.version=CASE WHEN c.name IS NULL
                THEN ? ELSE ? END
            WHERE (? IS NULL OR e.name=?) GROUP BY e.name
        """, (self.general_version, self.general_version + ":character-v1", name, name)):
            self.counts[key] = pos, neg, missing

    def review_round(self, config, pool, skipped, stop):
        """Update scores from local features only, keeping the scan's exclusions."""
        name, tags, _, cutoff = config
        character = name in self.profiles
        version = self.general_version + (":character-v1" if character else "")
        vocab = self.characters if character else self.names
        offset = len(self.names) if character else 0
        columns = [offset + vocab.index(t) for t in tags if not t.startswith("except:")]
        updated = []
        with closing(self.open()) as db:
            votes, pos, predict = self._examples(db, name, character, columns, cutoff)
            self._counts(db, name)
            for _, path, digest, identity in pool:
                if stop():
                    return None
                if digest in votes:
                    if character and votes[digest]:
                        updated.append((1., path, digest, identity))
                    continue
                row = db.execute("SELECT vector FROM features WHERE version=? AND sha=?",
                                 (version, digest)).fetchone()
                if row is None:
                    raise ValueError("missing_features")
                vector = np.frombuffer(row[0], "<f2").astype(np.float32)
                score = predict(vector)
                updated.append((score, path, digest, identity))
        updated.sort(key=lambda row: -row[0])
        return updated, boundary_examples(updated, cutoff, skipped.union(votes))


    def infer(self, stream):
        with Image.open(stream) as image:
            if self.stopping():
                raise InterruptedError("cancelled")
            # Image.open starts at frame zero. Avoid counting frames in long GIFs.
            self.animated = getattr(image, "is_animated", False)
            return self.predict(wd_input(reduced_frame(image, 448), 448))

    def predict(self, batch):
        if self.session is None:
            self.session = OnnxProcess(self.folder / "model.onnx")
        preds = self.session.run(batch)
        if len(preds) != self.size or not np.isfinite(preds).all():
            raise RuntimeError("wd_output_mismatch")
        indices = self.indices + self.character_indices if self.character else self.indices
        return preds[indices].astype("<f2")

    def close(self):
        """Release the model process. The next inference starts it again."""
        if self.session is not None:
            self.session.close()

    def feature(self, db, path, *, identity_only=False):
        def identity_of(st):
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns

        with path.open("rb") as f:
            identity = identity_of(os.fstat(f.fileno()))
            if identity[2] > 256 * 1024**2:
                raise ValueError(f"file_limit {identity[2]//1024**2} MiB")
            sha256 = hashlib.sha256()
            remaining = identity[2]
            while remaining:
                if self.stopping():
                    raise InterruptedError("cancelled")
                data = f.read(min(1024**2,remaining))
                if not data:
                    raise ValueError("changed")
                sha256.update(data)
                remaining -= len(data)
            sha = sha256.hexdigest()
            if identity_of(os.fstat(f.fileno())) != identity:
                raise ValueError("changed")
            sample = db.execute("SELECT 1 FROM sampling WHERE version=? AND sha=?",
                                (self.version,sha)).fetchone()
            if sample:
                self.samples[path] = True
            if identity_only:
                return sha, identity, None
            row = db.execute("SELECT vector FROM features WHERE version=? AND sha=?",
                             (self.version, sha)).fetchone()
            if row:
                vector = np.frombuffer(row[0], "<f2")
            else:
                f.seek(0)
                self.animated = False
                vector = self.infer(f)
                if identity_of(path.stat()) != identity:
                    raise ValueError("changed")
                with db:
                    if self.animated:
                        self.samples[path] = True
                        db.execute("INSERT OR REPLACE INTO sampling VALUES(?,?,?,?)",
                                   (self.version,sha,"[0]",None))
                    db.execute("INSERT OR IGNORE INTO features VALUES(?,?,?)",
                               (self.version, sha, vector.tobytes()))
            if self.character and self.cache_general:
                # A vote in a topic search with character blocks needs the general vector.
                with db:
                    if sample or path in self.samples:
                        db.execute("""INSERT OR IGNORE INTO sampling
                                      SELECT ?,sha,frames,total FROM sampling WHERE version=? AND sha=?""",
                                   (self.general_version,self.version,sha))
                    db.execute("INSERT OR IGNORE INTO features VALUES(?,?,?)",
                               (self.general_version, sha, vector[:len(self.names)].tobytes()))
            return sha, identity, vector.astype(np.float32)

    def evaluation(self, name, rows):
        """Freeze predictions, excluding all hashes used for teaching this filter."""
        with closing(self.open()) as db:
            known = {r[0] for r in db.execute("SELECT sha FROM examples WHERE name=?", (name,))}
            labels = dict(db.execute("SELECT sha,label FROM evaluation_labels WHERE name=?", (name,)))
        unique = {}
        for row in rows:
            if row[2] not in known:
                unique.setdefault(row[2], row)
        return [unique[k] for k in sorted(unique)], {k:v for k,v in labels.items() if k in unique}

    def record_evaluation(self, name, digest, label):
        with closing(self.open()) as db, db:
            db.execute("INSERT OR REPLACE INTO evaluation_labels VALUES(?,?,?)", (name,digest,label))

    def vote(self, name, sha, value):
        self.evaluations.pop(name, None)
        with closing(self.open()) as db, db:
            if value is None:
                db.execute("DELETE FROM examples WHERE name=? AND sha=?", (name, sha))
            else:
                db.execute("INSERT OR REPLACE INTO examples VALUES(?,?,?)", (name, sha, value))
            self._counts(db, name)

    def set_blocked(self, name, enabled):
        if name not in self.profiles:
            raise ValueError("unknown_character")
        with closing(self.open()) as db, db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO blocked_characters VALUES(?)", (name,))
            else:
                db.execute("DELETE FROM blocked_characters WHERE name=?", (name,))
        if enabled:
            self.blocked.add(name)
        else:
            self.blocked.discard(name)

    def _examples(self, db, name, character, columns, cutoff):
        version = self.general_version + (":character-v1" if character else "")
        votes = dict(db.execute("SELECT sha,vote FROM examples WHERE name=?", (name,)))
        sums = {}
        # Exclude identical WD vectors from separate folds, including conflicting votes.
        seen = {}
        candidates = {}
        sizes = [0, 0]
        for vote, blob in db.execute("""SELECT vote,vector FROM examples JOIN features USING(sha)
                                       WHERE name=? AND version=? ORDER BY examples.sha""", (name, version)):
            v = np.frombuffer(blob, "<f2").astype(np.float32)
            key = hashlib.sha256(blob).digest()
            if key not in seen:
                seen[key] = vote
                if sizes[vote] < topic_classifier.MAX_CLASS:
                    candidates[key] = (vote,v)
                    sizes[vote] += 1
            elif seen[key] != vote and key in candidates:
                del candidates[key]
                sizes[seen[key]] -= 1
            sums[vote] = sums.get(vote, 0) + unit(v * self.weights if character else v)
        pos, neg = (unit(sums[k]) if k in sums else None for k in (1, 0))
        groups = ([], [])
        for label, raw in candidates.values():
            groups[label].append(raw)
        def transform(v):
            return unit(v * self.weights if character else v[:len(self.names)])
        def baseline(v, positive, negative):
            return self._score(v, columns, positive, negative, character)
        model, report = topic_classifier.fit(groups, transform, baseline, cutoff)
        self.evaluations[name] = report

        def score(v):
            value = baseline(v, pos, neg)
            return model.score(transform(v), value) if model else value
        return votes, pos, score

    def _score(self, vector, columns, pos, neg, character):
        if not character:
            return rank(vector[:len(self.names)], columns, pos, neg)
        weighted = vector * self.weights
        similarity = rank(weighted, [], pos, neg)
        confidence = rank(vector, columns, None, None)
        if neg is not None:
            confidence *= 1 - 0.5 * max(0., float(unit(weighted) @ neg))
        return max(confidence, similarity)

    def _condition(self, db, name, character):
        raw, cutoff = db.execute("SELECT tags,cutoff FROM topics WHERE name=?", (name,)).fetchone()
        tags = json.loads(raw)
        vocab = self.characters if character else self.names
        offset = len(self.names) if character else 0
        include = [offset + vocab.index(t) for t in tags if not t.startswith("except:")]
        exclude = [offset + vocab.index(t[7:]) for t in tags if t.startswith("except:")]
        votes, pos, predict = self._examples(db, name, character, include, cutoff)

        def matches(digest, vector):
            if exclude and np.max(vector[exclude]) >= 0.5:
                return False
            if digest in votes:
                return bool(votes[digest])
            if not include and pos is None:
                return False
            # Zero is a review setting. It must never block an entire library.
            threshold = cutoff or 35
            return predict(vector) >= threshold / 100
        return matches

    def scan(self, config, paths, seed, stop, progress, previous=False, *, collect_all=False,
             character=False, required_topic=None):
        self.issues = []
        self.samples = {}
        self.stopping = stop
        name, tags, note, cutoff = config
        self.character = character
        self.cache_general = not character
        self.version = self.general_version + (":character-v1" if character else "")
        names = self.characters if character else self.names
        offset = len(self.names) if character else 0
        columns = [offset + names.index(t) for t in tags if not t.startswith("except:")]
        exceptions = [offset + names.index(t[7:]) for t in tags if t.startswith("except:")]
        results, skipped = [], 0
        with closing(self.open()) as db:
            if db.execute("SELECT 1 FROM topics WHERE name=?", (name,)).fetchone():
                profile = db.execute("SELECT 1 FROM character_filters WHERE name=?", (name,)).fetchone()
                if bool(profile) != character:
                    raise ValueError("filter_type_mismatch")
            if seed:
                sha, identity, _ = self.feature(db, seed[0])
                if identity != seed[1]:
                    raise ValueError("source_changed")
            with db:
                db.execute("INSERT OR REPLACE INTO topics VALUES(?,?,?,?)",
                           (name, json.dumps(tags), note, cutoff))
                if character:
                    db.execute("INSERT OR IGNORE INTO character_filters VALUES(?)", (name,))
                    self.profiles.add(name)
                if seed:
                    db.execute("INSERT OR REPLACE INTO examples VALUES(?,?,1)", (name, sha))
            votes, pos, predict = self._examples(db, name, character, columns, cutoff)
            self._counts(db, name)
            blocks = [] if previous else [self._condition(db, n, True) for n in self.blocked if n != name]
            required = (self._condition(db, required_topic, False)
                        if character and required_topic and not previous else None)
            if blocks and not character:
                self.character = True
                self.version = self.general_version + ":character-v1"
            self.ignored = 0
            if not previous and not columns and pos is None:
                return "seed"
            matched = 0
            for i, path in enumerate(paths, 1):
                if stop():
                    return None
                if i <= 50 or i % 10 == 0 or i == len(paths):
                    progress(i, len(paths), len(results) if previous else matched, skipped)
                try:
                    digest, identity, vector = self.feature(db, path, identity_only=previous)
                except (OSError, ValueError, Image.DecompressionBombError, SyntaxError, EOFError) as exc:
                    if stop():
                        return None
                    self.issues.append((path, type(exc).__name__, str(exc)))
                    skipped += 1
                    continue
                if previous:
                    if digest in votes:
                        results.append((votes[digest], path, digest, identity))
                    continue
                if digest in votes and (not character or not votes[digest]):
                    continue
                if exceptions and np.max(vector[exceptions]) >= 0.5:
                    continue
                if any(matches(digest, vector) for matches in blocks):
                    self.ignored += 1
                    continue
                if required and not required(digest, vector):
                    continue
                score = 1.0 if digest in votes else predict(vector)
                matched += int(score >= cutoff / 100)
                if collect_all or score >= cutoff / 100:
                    results.append((score, path, digest, identity))
        return sorted(results, key=lambda r: -r[0]), skipped, len(votes)


def evaluate(rows, labels, cutoff):
    """Only human-labelled hashes enter denominators. Missing ratios stay undefined."""
    tp = fp = tn = fn = 0
    errors = []
    for row in rows:
        score, _, digest, _ = row
        if digest not in labels:
            continue
        predicted = score >= cutoff / 100
        actual = bool(labels[digest])
        if predicted != actual:
            errors.append(row)
        if predicted:
            if actual:
                tp += 1
            else:
                fp += 1
        elif actual:
            fn += 1
        else:
            tn += 1
    return dict(tp=tp,fp=fp,tn=tn,fn=fn,
                precision=tp/(tp+fp) if tp+fp else None,
                recall=tp/(tp+fn) if tp+fn else None), errors


def boundary_examples(rows, cutoff, excluded, limit=12):
    """Alternate nearest unseen examples on either side. Fill from the available side."""
    groups = ([], [])
    seen = set(excluded)
    for row in rows:
        if row[2] in seen:
            continue
        seen.add(row[2])
        groups[int(row[0] >= cutoff / 100)].append(row)
    for side in groups:
        side.sort(key=lambda row: abs(row[0] - cutoff / 100), reverse=True)
    batch = []
    while len(batch) < limit and any(groups):
        for side in groups:
            if side and len(batch) < limit:
                batch.append(side.pop())
    return batch


def unit(v):
    return v / max(float(np.linalg.norm(v)), 1e-8)


def rank(vector, columns, pos, neg):
    """Ranking heuristic, not a probability. Only general WD labels are used."""
    tag = float(max(vector[columns])) if columns else 0.
    x = unit(vector)
    positive = float(x @ pos) if pos is not None else 0.
    negative = float(x @ neg) if neg is not None else 0.
    if columns:
        return float(np.clip(tag + .25 * (positive - negative), 0, 1))
    return float(np.clip(positive - .6 * negative, 0, 1))
