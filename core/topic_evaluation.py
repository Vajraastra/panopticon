"""Muestra a ciegas y estimación de precisión y sensibilidad de un filtro.

Con un tema raro, una muestra al azar casi no contiene coincidencias y la precisión
no significa nada. Se reparte la revisión entre lo que el filtro acepta y lo que
rechaza, y cada respuesta se pondera por las imágenes que representa.
"""
import numpy as np

LIMIT = 120
NEAR = 200  # rechazadas con más puntuación: ahí se concentran los casos que se escapan


def balanced(rows, cutoff, limit=LIMIT):
    """(muestra, estratos). `rows` no repite huellas. El orden por SHA-256 no depende
    del contenido, así que sirve de azar reproducible y permite terminar antes."""
    rows = sorted(rows, key=lambda r: r[2])
    if len(rows) <= limit:
        return rows, [rows]
    accepted = [r for r in rows if r[0] >= cutoff / 100]
    rejected = sorted((r for r in rows if r[0] < cutoff / 100), key=lambda r: (-r[0], r[2]))
    near, far = (sorted(part, key=lambda r: r[2]) for part in (rejected[:NEAR], rejected[NEAR:]))
    half, quarter = limit // 2, limit // 4
    # Las plazas que un grupo no llena pasan al siguiente.
    far_n = min(len(far), quarter)
    near_n = min(len(near), half - far_n)
    accepted_n = min(len(accepted), limit - near_n - far_n)
    near_n = min(len(near), limit - accepted_n - far_n)
    far_n = min(len(far), limit - accepted_n - near_n)
    sample = accepted[:accepted_n] + near[:near_n] + far[:far_n]
    return sorted(sample, key=lambda r: r[2]), [part for part in (accepted, near, far) if part]


def estimate(strata, labels, cutoff, draws=4000):
    """{'precision': (valor, mínimo, máximo) | None, 'recall': igual}. Intervalo del 95 %."""
    cells = []
    for rows in strata:
        for predicted in (True, False):
            digests = [r[2] for r in rows if (r[0] >= cutoff / 100) == predicted]
            seen = [labels[d] for d in digests if d in labels]
            if digests:
                cells.append((predicted, len(digests), len(seen), sum(seen)))
    rng = np.random.default_rng(1)
    point = {True: 0., False: 0.}
    # Extremos de Clopper-Pearson por grupo: pocos positivos y muchos. Una sola
    # distribución con prior inventa casos perdidos en un grupo grande sin ninguno
    # visto, y el margen de la sensibilidad queda corto.
    few = {True: np.zeros(draws), False: np.zeros(draws)}
    many = {True: np.zeros(draws), False: np.zeros(draws)}
    missing = {True: False, False: False}
    for predicted, total, seen, positive in cells:
        if not seen:
            missing[predicted] = True
            continue
        point[predicted] += total * positive / seen
        # Lo revisado se conoce. Solo es incierto el resto del grupo.
        negative, rest = seen - positive, total - seen
        low = rng.beta(positive, negative + 1, draws) if positive else np.zeros(draws)
        high = rng.beta(positive + 1, negative, draws) if negative else np.ones(draws)
        few[predicted] += positive + rng.binomial(rest, low)
        many[predicted] += positive + rng.binomial(rest, high)
    accepted = sum(total for predicted, total, _, _ in cells if predicted)
    result = {"precision": None, "recall": None}
    if accepted and not missing[True]:
        result["precision"] = _interval(point[True] / accepted, few[True] / accepted, many[True] / accepted)
    actual = point[True] + point[False]
    if actual and not missing[True] and not missing[False]:
        result["recall"] = _interval(point[True] / actual, _share(few[True], many[False]),
                                     _share(many[True], few[False]))
    return result


def _share(found, missed):
    return found / np.maximum(found + missed, 1e-9)


def _interval(value, lowest, highest):
    low, high = np.quantile(lowest, .025), np.quantile(highest, .975)
    return value, min(value, float(low)), max(value, float(high))
