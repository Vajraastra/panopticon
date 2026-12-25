"""Muestra equilibrada de Evaluar: reparto, ponderación y márgenes. Sin modelo ni ventana."""
import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np

from core.topic_evaluation import LIMIT, balanced, estimate


def row(i, score):
    return score, Path(f"{i}.png"), hashlib.sha256(str(i).encode()).hexdigest(), None


def collection(seed, size=3000, rate=.02):
    """Tema raro: el filtro encuentra el 80 % y se equivoca en algunas aceptadas."""
    rng = np.random.default_rng(seed)
    rows, truth = [], {}
    for i in range(size):
        real = rng.random() < rate
        hit = rng.random() < (.8 if real else .005)
        score = rng.uniform(.1, 1) if hit else rng.uniform(.03, .1) if real else rng.uniform(0, .1) ** 1.5
        rows.append(row(i, score))
        truth[rows[-1][2]] = int(real)
    return rows, truth


def exact(rows, truth, cutoff=10):
    predicted = [truth[r[2]] for r in rows if r[0] >= cutoff / 100]
    return sum(predicted) / len(predicted), sum(predicted) / sum(truth.values())


rows, truth = collection(0)
sample, strata = balanced(rows, 10)
digests = [r[2] for r in sample]
assert len(sample) == LIMIT == len(set(digests)) and digests == sorted(digests)
assert sum(len(s) for s in strata) == len(rows)
assert balanced(list(reversed(rows)), 10)[0] == sample
assert sum(r[0] >= .1 for r in sample) >= 50
small = rows[:LIMIT]
assert balanced(small, 10)[0] == sorted(small, key=lambda r: r[2])
for cutoff in (0, 100):  # todo aceptado, nada aceptado
    assert len(balanced(rows, cutoff)[0]) == LIMIT
few = [row(i, .9) for i in range(3)] + [row(i, .01) for i in range(3, 400)]
assert len(balanced(few, 10)[0]) == LIMIT
print("OK: mixed, reproducible sample of the expected size")

labels = {d: truth[d] for d in digests}
assert estimate(strata, {}, 10) == {"precision": None, "recall": None}
full = estimate(strata, truth, 10)
for key, value in zip(("precision", "recall"), exact(rows, truth)):
    assert np.allclose(full[key], value), (key, full[key], value)
only_accepted = {r[2]: truth[r[2]] for r in rows if r[0] >= .1}
partial = estimate(strata, only_accepted, 10)
assert partial["recall"] is None and partial["precision"]
assert estimate([rows], {r[2]: 0 for r in rows}, 10)["recall"] is None
print("OK: reviewing everything matches the exact result, missing groups stay undefined")

inside, error, plain, width = {"precision": 0, "recall": 0}, {"precision": [], "recall": []}, [], {"precision": [], "recall": []}
trials = 200
for seed in range(trials):
    rows, truth = collection(seed + 1)
    sample, strata = balanced(rows, 10)
    labels = {r[2]: truth[r[2]] for r in sample}
    result = estimate(strata, labels, 10)
    raw = [(r[0] >= .1, truth[r[2]]) for r in sample]
    real = exact(rows, truth)
    plain.append(sum(p and t for p, t in raw) / max(1, sum(t for _, t in raw)) - real[1])
    for key, value in zip(inside, real):
        point, low, high = result[key]
        assert 0 <= low <= point <= high <= 1
        inside[key] += low <= value <= high
        error[key].append(point - value)
        width[key].append(high - low)
for key in inside:
    print(f"   {key}: margen contiene el valor real {inside[key]/trials:.0%} · amplitud media {np.mean(width[key]):.2f} · sesgo {np.mean(error[key]):+.3f}")
    assert inside[key] / trials >= .93, (key, inside)
assert abs(np.mean(error["recall"])) < abs(np.mean(plain)), (np.mean(error["recall"]), np.mean(plain))
print(f"OK: margins cover the real value (unweighted recall bias {np.mean(plain):+.3f})")
