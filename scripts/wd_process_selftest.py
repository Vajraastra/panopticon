"""Motor WD en proceso aparte: misma salida, sin congelar, recuperable y sin residuos.
La parte con el modelo real se omite si no está descargado."""
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np

from core.ai.onnx_process import OnnxProcess


def fails(fn, text):
    try:
        fn()
    except RuntimeError as exc:
        assert text in str(exc), exc
    else:
        raise AssertionError("RuntimeError expected")


batch = np.random.default_rng(1).integers(0, 255, (1, 448, 448, 3)).astype(np.float32)
with tempfile.TemporaryDirectory() as folder:
    broken = Path(folder) / "model.onnx"
    broken.write_bytes(b"not a model")
    engine = OnnxProcess(broken)
    fails(lambda: engine.run(batch), ":")
    assert engine.proc is None
print("OK: damaged model is reported, not skipped as images")

model = ROOT / "models/wd_tagger/eva02-large-v3/model.onnx"
if not model.exists():
    print("SKIP: real model not downloaded")
    sys.exit()
engine, box = OnnxProcess(model), []
worker = threading.Thread(target=lambda: box.append(engine.run(batch)))
pauses = []
worker.start()
while worker.is_alive():
    start = time.perf_counter()
    time.sleep(.005)
    pauses.append(time.perf_counter() - start)
assert max(pauses) < .3, max(pauses)
fails(lambda: engine.run(batch[:, :8]), "wd_input_shape")
assert engine.size == 448
print(f"OK: longest main-thread pause while loading {max(pauses)*1000:.0f} ms")

killed = engine.proc
killed.kill()
killed.wait()
assert np.array_equal(engine.run(batch), box[0])
second = engine.proc
threading.Timer(.3, second.kill).start()
fails(lambda: [engine.run(batch) for _ in range(5)], "wd_engine_stopped")
engine.run(batch)
last = engine.proc
engine.close()
engine.close()
assert last.poll() is not None
print("OK: restart after a crash, failure mid-inference, close is repeatable")

import onnxruntime as ort
session = ort.InferenceSession(str(model))
expected = session.run(None, {session.get_inputs()[0].name: batch})[0][0]
assert np.array_equal(expected, box[0])
print("OK: identical output to the in-process default session")

# Dataset Tagger: mismos captions que con la sesión anterior y motor cerrado al acabar el lote.
from PIL import Image
from PySide6.QtCore import QCoreApplication
from modules.dataset_tagger.logic.caption_worker import CaptionWorker
from modules.dataset_tagger.logic.providers.wd_tagger import WDTaggerProvider
app = QCoreApplication([])
with tempfile.TemporaryDirectory() as folder:
    images = []
    for i, color in enumerate(("navy", "white")):
        images.append(str(Path(folder) / f"{i}.png"))
        picture = Image.new("RGB", (640, 400), color)
        picture.paste("orange", (200, 80, 440, 320))
        picture.save(images[-1])
    provider = WDTaggerProvider(model, model.with_name("selected_tags.csv"), general_threshold=.2)
    text = provider.caption(images[0])
    provider._ensure_loaded()
    preds = session.run(None, {session.get_inputs()[0].name: provider._preprocess(images[0])})[0][0]
    order = sorted((i for i, p in enumerate(preds) if provider._cats[i] == 0 and p > .2), key=lambda i: -preds[i])
    tags = [provider._names[i] for i in order]
    assert tags and text.endswith(", ".join(t.replace("_", " ") if len(t) > 3 else t for t in tags)), (text, tags)
    errors, ended = [], []
    worker = CaptionWorker(None, "wd", folder, ["pony"], images=images, providers={"pony": provider}, model_names={"pony": "wd"})
    worker.error.connect(lambda *a: errors.append(a))
    process = provider._engine.proc
    worker.finished_all.connect(lambda *a: ended.append((a, process.poll() is not None)))
    worker.run()
    assert not errors and ended == [((2, 0), True)], (errors, ended)
print("OK: Dataset Tagger captions match and the model process ends with the batch")
