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

from core.ai.onnx_process import SHAPE, OnnxProcess


def fails(fn, text):
    try:
        fn()
    except RuntimeError as exc:
        assert text in str(exc), exc
    else:
        raise AssertionError("RuntimeError expected")


batch = np.random.default_rng(1).integers(0, 255, SHAPE).astype(np.float32)
with tempfile.TemporaryDirectory() as folder:
    broken = Path(folder) / "model.onnx"
    broken.write_bytes(b"not a model")
    engine = OnnxProcess(broken)
    fails(lambda: engine.run(batch), ":")
    assert engine.proc is None
    fails(lambda: engine.run(batch[:, :8]), "wd_input_shape")
print("OK: damaged model and wrong shape are reported, not skipped as images")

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
