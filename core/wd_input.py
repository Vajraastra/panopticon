"""Shared RGB to WD ONNX input conversion."""
import numpy as np
from PIL import Image


def wd_input(img, target_size):
    if img.mode != "RGB":
        # aplanar transparencia sobre blanco para no meter halos negros
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
            img = Image.alpha_composite(bg, img).convert("RGB")
        else:
            img = img.convert("RGB")

    w, h = img.size
    m = max(w, h)
    square = Image.new("RGB", (m, m), (255, 255, 255))
    square.paste(img, ((m - w) // 2, (m - h) // 2))
    if m != target_size:
        square = square.resize((target_size, target_size), Image.BICUBIC)

    arr = np.asarray(square, dtype=np.float32)
    arr = arr[:, :, ::-1]                 # RGB -> BGR
    return np.expand_dims(arr, axis=0)    # NHWC [1,H,W,3]
