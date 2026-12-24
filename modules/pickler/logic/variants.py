"""Opt-in grouping by composition, not by character or subject."""
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps
from scipy.spatial import cKDTree

from core.visual_topics import reduced_frame


def _identity(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


@dataclass(frozen=True)
class Variant:
    path: Path
    identity: tuple
    caption: tuple | None


def unchanged(item):
    return (_identity(item.path) == item.identity and
            _identity(item.path.with_suffix(".txt")) == item.caption)


def read_variant(item, edge):
    if not item.identity or item.identity[2] > 256 * 1024**2 or not unchanged(item):
        raise ValueError("changed_or_large")
    with Image.open(item.path) as source:
        image = ImageOps.exif_transpose(reduced_frame(source, edge))
        image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        if "A" in image.getbands() or "transparency" in image.info:
            layer = image.convert("RGBA")
            image = Image.new("RGB", layer.size, "white")
            image.paste(layer, mask=layer.getchannel("A"))
        result = image.convert("RGB")
    if not unchanged(item):
        raise ValueError("changed")
    return result


def signature(image):
    pixels = cv2.resize(np.asarray(image), (48, 48), interpolation=cv2.INTER_AREA)
    color = cv2.resize(pixels, (8, 8), interpolation=cv2.INTER_AREA)
    light = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    coarse = cv2.resize(light, (4, 4), interpolation=cv2.INTER_AREA)
    edges = np.stack([cv2.Sobel(light, cv2.CV_32F, x, y) for x, y in ((1,0),(0,1))])
    edges = np.clip(edges, -128, 128).ravel()
    norm = np.linalg.norm(edges)
    if norm:
        edges /= norm
    key = np.append(coarse.ravel(), 1000 * np.log(image.width / image.height))
    return key, color.astype(np.int16), edges.astype(np.float16), image.width/image.height


def groups_for(items, signatures, strict, stop):
    if len(items) < 2:
        return []
    tree = cKDTree([s[0] for s in signatures])
    assigned = np.zeros(len(items), dtype=bool)
    colors = np.stack([s[1] for s in signatures])
    ratios = np.array([s[3] for s in signatures])
    groups = []
    similarity, color_limit, radius = (0.91, 10, 65) if strict else (0.75, 21, 124)
    for i, (key, color, edges, ratio) in enumerate(signatures):
        if stop():
            return []
        if assigned[i]:
            continue
        anchor = edges.astype(np.float32)
        flat = not np.any(anchor)
        group = [items[i]]
        candidates = np.asarray(tree.query_ball_point(key, radius), dtype=np.intp)
        candidates = candidates[(candidates > i) & ~assigned[candidates]]
        candidates = candidates[np.abs(ratio / ratios[candidates] - 1) <= .04]
        candidates.sort()
        for start in range(0, len(candidates), 256):
            if stop():
                return []
            batch = candidates[start:start+256]
            delta = np.abs(colors[batch] - color).sum(axis=(1,2,3), dtype=np.int32)
            for j in batch[delta <= (1 if flat else color_limit) * color.size]:
                other_edges = signatures[j][2]
                if flat:
                    if np.any(other_edges):
                        continue
                elif anchor @ other_edges.astype(np.float32) < similarity:
                    continue
                group.append(items[j])
                assigned[j] = True
        if len(group) > 1:
            groups.append(group)
    return groups


def find_sets(paths, strict, stop, progress):
    items, signatures, skipped = [], [], []
    for index, path in enumerate(dict.fromkeys(paths), 1):
        if stop():
            return None
        try:
            item = Variant(path, _identity(path), _identity(path.with_suffix(".txt")))
            signatures.append(signature(read_variant(item, 256)))
            items.append(item)
        except (OSError, ValueError, EOFError, SyntaxError, Image.DecompressionBombError, cv2.error):
            skipped.append(path)
        if index % 10 == 0 or index == len(paths):
            progress(index, len(paths), len(items), len(skipped))
    groups = groups_for(items, signatures, strict, stop)
    return None if stop() else (groups, skipped)
