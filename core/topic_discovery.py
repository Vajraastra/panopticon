"""Discover recurring general WD tags without creating a filter or recording votes."""
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Theme:
    tag: str
    count: int
    examples: tuple
    related: tuple


@dataclass(frozen=True)
class Discovery:
    themes: tuple
    unique: int
    duplicates: int
    blocked: int
    failed: int


class Recurring:
    """Bound representative images per tag and pair counts to common tags."""
    def __init__(self, names):
        self.names = names
        self.counts = Counter()
        self.best = defaultdict(list)
        self.top = []

    def add(self, scores, path, identity):
        ids = np.flatnonzero(scores >= .35)
        if len(ids) > 12:
            strongest = ids[np.argsort(-scores[ids],kind="stable")[:12]]
        else:
            strongest = ids
        self.top.append(tuple(sorted(strongest.tolist())))
        for i in ids.tolist():
            self.counts[i] += 1
            choices = self.best[i]
            value = float(scores[i])
            if len(choices) < 3 or value > choices[-1][0]:
                choices.append((value,path,identity))
                choices.sort(key=lambda item: -item[0])
                del choices[3:]

    def finish(self, stop):
        # Demote nearly universal labels rather than hiding them.
        n = len(self.top)
        keys = sorted((i for i,v in self.counts.items() if v>=2),
                      key=lambda i:(self.counts[i] >= .85*n, -self.counts[i], self.names[i]))
        shortlist = set(keys[:200])
        pairs = Counter()
        for row in self.top:
            if stop():
                return None
            pairs.update(combinations((i for i in row if i in shortlist),2))
        neighbors = defaultdict(list)
        for (i,j), count in pairs.items():
            if count<2:
                continue
            overlap = count / (self.counts[i]+self.counts[j]-count)
            for a,b in ((i,j),(j,i)):
                neighbors[a].append((-overlap,self.names[b]))
        return tuple(Theme(self.names[i],self.counts[i],tuple(self.best[i]),
                           tuple(name for _,name in sorted(neighbors[i])[:3])) for i in keys)


def discover(index, paths, stop, progress):
    """Runs in the topic worker. Only the existing WD feature cache is populated."""
    index.issues, index.samples, index.ignored = [], {}, 0
    index.stopping = stop
    index.character = bool(index.blocked)
    index.cache_general = True
    index.version = index.general_version + (":character-v1" if index.character else "")
    seen = set()
    duplicates = 0
    summary = Recurring(index.names)
    with closing(index.open()) as db:
        blocks = [index._condition(db, name, True) for name in sorted(index.blocked)]
        for i,path in enumerate(paths,1):
            if stop():
                return None
            if i <= 50 or i%10 == 0 or i==len(paths):
                progress(i,len(paths),len(summary.top),len(index.issues))
            try:
                digest, identity, scores = index.feature(db,Path(path))
            except (OSError, ValueError, Image.DecompressionBombError, SyntaxError, EOFError) as exc:
                if stop():
                    return None
                index.issues.append((path,type(exc).__name__,str(exc)))
                continue
            if digest in seen:
                duplicates += 1
                continue
            seen.add(digest)
            if any(match(digest,scores) for match in blocks):
                index.ignored += 1
                continue
            summary.add(scores[:len(index.names)],path,identity)
    themes = summary.finish(stop)
    if themes is None or stop():
        return None
    return Discovery(themes,len(summary.top),duplicates,index.ignored,len(index.issues))
