"""Small per-filter classifiers over cached WD features. No external model files."""
from dataclasses import dataclass

import numpy as np

MIN_CLASS = 12
MAX_CLASS = 128


@dataclass(frozen=True)
class Evaluation:
    state: str
    positive: int
    negative: int
    baseline: float = 0.
    learned: float = 0.
    cutoff: int = 0


class Neighbors:
    """Five nearest examples in a projection fitted on training data only."""

    def __init__(self, x, labels):
        spread = x.var(axis=0)
        size = min(128, len(spread))
        self.axes = np.argpartition(spread, -size)[-size:]
        self.points = np.ascontiguousarray(x[:, self.axes])
        self.labels = labels

    def score(self, features, base):
        delta = self.points - features[self.axes]
        distance = np.einsum("ij,ij->i", delta, delta)
        nearest = np.argpartition(distance, 4)[:5]
        weights = 1. / (.01 + distance[nearest])
        estimate = float(weights @ self.labels[nearest] / weights.sum())
        # Reduce the influence of remote neighbours.
        influence = .85 / (1. + float(distance[nearest].min()))
        return float(np.clip(base + influence * (estimate - base), 0., 1.))


def fit(groups, transform, baseline, cutoff):
    """Compare held-out decisions at the same threshold, using a balanced sample."""
    n = min(len(groups[0]), len(groups[1]), MAX_CLASS)
    counts = len(groups[1]), len(groups[0])
    if n < MIN_CLASS:
        return None, Evaluation("collect", *counts)
    # Samples arrive in SHA order. Avoid a recency bias when limiting memory.
    raw = [v for group in groups for v in group[:n]]
    x = np.stack([transform(v) for v in raw])
    labels = np.repeat([0, 1], n)
    folds = np.arange(2*n) % n % 4
    threshold = cutoff or 35
    correct = np.zeros((2, 2), dtype=int)
    for fold in range(4):
        train = folds != fold
        model = Neighbors(x[train], labels[train])
        centroids = []
        for label in (1, 0):
            center = x[train & (labels == label)].sum(axis=0)
            centroids.append(center / max(float(np.linalg.norm(center)), 1e-8))
        for i in np.flatnonzero(~train):
            base = baseline(raw[i], *centroids)
            for method, value in enumerate((base, model.score(x[i], base))):
                correct[method, labels[i]] += (value >= threshold / 100) == labels[i]
    before, after = correct.mean(axis=1) / n
    # Never trade additional misses for fewer false alarms, or the reverse.
    use = (after >= .70 and after - before >= .05 - 1e-9
           and np.all(correct[1] >= correct[0]))
    report = Evaluation("active" if use else "baseline", n, n, before, after, threshold)
    return (Neighbors(x, labels) if use else None), report
