"""Inferencia ONNX en un proceso aparte.

ONNX Runtime retiene el GIL mientras carga el modelo: con EVA02 (1.2 GB) la ventana
se congelaba ~1.5 s aunque la carga ocurriera en un QThread. En otro proceso la
interfaz sigue viva, y cerrarlo devuelve la memoria del modelo.

Este mismo archivo es el programa hijo. Protocolo por tuberías: el hijo responde
tramas `estado (1 byte) + longitud (8 bytes) + datos`; la entrada es un lote
float32 de forma fija.
"""
import os
import struct
import sys

SHAPE = (1, 448, 448, 3)
HEADER = struct.Struct("<BQ")


class OnnxProcess:
    """Una sesión. Se usa desde un hilo de trabajo; close() puede venir de otro."""

    def __init__(self, model, threads=None):
        self.model = str(model)
        # Todos los hilos lógicos: 1.4 s por imagen frente a 2.0 s con el valor por
        # defecto (solo núcleos físicos) en un Ryzen 7 5700X, con la misma salida.
        self.threads = threads or os.cpu_count() or 1
        self.proc = None

    def run(self, batch):
        import numpy as np

        batch = np.ascontiguousarray(batch, dtype="<f4")
        if batch.shape != SHAPE:
            raise RuntimeError(f"wd_input_shape {batch.shape}")
        # RuntimeError y no OSError: quien escanea trata OSError como «imagen omitida»,
        # y un motor caído no debe convertir la carpeta entera en omisiones.
        try:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            proc = self.proc
            proc.stdin.write(memoryview(batch).cast("B"))
            proc.stdin.flush()
            return np.frombuffer(self._reply(proc), "<f4")
        except (OSError, EOFError, ValueError, AttributeError) as exc:
            self.close()
            raise RuntimeError(f"wd_engine_stopped {exc}".strip()) from exc
        except RuntimeError:
            self.close()
            raise

    def _start(self):
        import subprocess
        import weakref

        from core.ai.child_process import lanzar

        self.close()
        self.proc = lanzar([sys.executable, "-I", os.path.abspath(__file__), self.model, str(self.threads)],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        weakref.finalize(self, _stop, self.proc)
        self._reply(self.proc)  # modelo cargado

    @staticmethod
    def _reply(proc):
        def read(size):
            data = proc.stdout.read(size)
            if len(data) != size:
                raise EOFError("closed")
            return data
        failed, size = HEADER.unpack(read(HEADER.size))
        data = read(size)
        if failed:
            raise RuntimeError(data.decode("utf-8", "replace"))
        return data

    def close(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            _stop(proc)


def _stop(proc):
    if proc.poll() is None:
        proc.kill()
    proc.wait()
    for pipe in (proc.stdin, proc.stdout):
        try:
            pipe.close()
        except OSError:
            pass


def _child(model, threads):
    # stdout es el canal de datos: cualquier print ajeno se desvía a stderr.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)

    def send(data, failed=0):
        out.write(HEADER.pack(failed, len(data)))
        out.write(data)
        out.flush()

    try:
        import numpy as np
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = int(threads)
        session = ort.InferenceSession(model, options)
        name = session.get_inputs()[0].name
        send(b"")
        size = int(np.prod(SHAPE)) * 4
        while True:
            data = sys.stdin.buffer.read(size)
            if len(data) != size:
                return
            batch = np.frombuffer(data, "<f4").reshape(SHAPE)
            send(session.run(None, {name: batch})[0][0].astype("<f4").tobytes())
    except Exception as exc:
        send(f"{type(exc).__name__}: {exc}".encode("utf-8"), 1)


if __name__ == "__main__":
    _child(sys.argv[1], sys.argv[2])
