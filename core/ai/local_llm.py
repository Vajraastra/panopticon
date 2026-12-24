"""Private on-demand llama.cpp service, adapted from Rena's process manager."""
import atexit
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import logging

import requests

from core.paths import ProjectPaths
from .child_process import lanzar

ROOT = ProjectPaths.root()
CONFIG = ROOT / "data" / "local_llm.json"
BINARY = ROOT / "models" / "llama-server" / "b13638-cuda-13.5" / (
    "llama-server.exe" if os.name == "nt" else "llama-server")
INTERNAL = "panopticon://internal"
DEFAULT = dict(model="", projector="", device="auto", context=4096, idle=5)


class EngineError(RuntimeError):
    pass


def settings():
    try:
        cfg = DEFAULT | json.loads(CONFIG.read_text(encoding="utf-8-sig"))
        if not all(isinstance(cfg[k], type(v)) for k, v in DEFAULT.items()):
            raise ValueError("local_llm.json")
        return cfg
    except FileNotFoundError:
        return DEFAULT.copy()
    except (OSError, ValueError, TypeError) as exc:
        logging.getLogger(__name__).warning("Invalid local_llm.json: %s", exc)
        return DEFAULT | {"model": "invalid-config"}


def inventory(folder=None):
    """Only first shards. Separate projectors, drafts and adapters."""
    folder = folder or Path.home() / ".lmstudio" / "models"
    result = []
    for path in folder.rglob("*.gguf"):
        name = path.name.lower()
        if re.search(r"(^|[-_.])(mmproj|mtp|dflash|draft|lora|projector)([-_.]|$)", name):
            continue
        part = re.search(r"-(\d+)-of-(\d+)\.gguf$", name)
        if part and int(part[1]) != 1:
            continue
        files = list(path.parent.glob("*mmproj*.gguf"))
        result.append((path, files[0] if len(files) == 1 else None))
    return sorted(result, key=lambda x: x[0].name.casefold())


def arguments(cfg):
    if not BINARY.is_file():
        raise EngineError(str(BINARY))
    for value in [cfg["model"]] + ([cfg["projector"]] if cfg["projector"] else []):
        path = Path(value)
        if not path.is_absolute() or path.suffix.lower() != ".gguf" or not path.is_file():
            raise EngineError(str(path))
    device = cfg["device"]
    if not re.fullmatch(r"auto|cpu|CUDA[0-9]+", device):
        raise EngineError(str(device))
    if not 1024 <= cfg["context"] <= 65536 or not 1 <= cfg["idle"] <= 120:
        raise EngineError("context / idle")
    args = [str(BINARY), "--model", cfg["model"], "--alias", "panopticon",
            "--offline", "--no-ui", "--jinja", "--reasoning", "off", "--parallel", "1",
            "--ctx-size", str(cfg["context"]), "--host", "127.0.0.1"]
    if device == "cpu":
        args += ["--device", "none", "--gpu-layers", "0", "--no-mmproj-offload", "--threads", "4"]
    else:
        args += ["--fit", "on", "--fit-target", "2048"]
        if device != "auto":
            args += ["--device", device]
    args += ["--mmproj", cfg["projector"]] if cfg["projector"] else ["--no-mmproj"]
    return args


class Engine:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = self.timer = self.current = None
        self.stopping = threading.Event()
        self.generation = 0

    def save(self, cfg):
        if cfg["model"]:
            arguments(cfg)
        if self.stopping.is_set() or not self.lock.acquire(False):
            raise EngineError("busy")
        try:
            CONFIG.parent.mkdir(exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=CONFIG.parent, delete=False,
                                             encoding="utf-8") as tmp:
                json.dump(cfg, tmp, indent=2)
            os.replace(tmp.name, CONFIG)
            self._stop()
        finally:
            self.lock.release()

    def _stop(self):
        self.generation += 1
        if self.timer:
            self.timer.cancel()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(4)
        self.proc = self.current = None

    def close(self):
        self.stopping.set()
        proc = self.proc
        if proc and proc.poll() is None:
            proc.terminate()
        with self.lock:
            self._stop()

    def _expire(self, generation):
        with self.lock:
            if generation == self.generation:
                self._stop()

    def _start(self, cfg, client):
        if self.current == cfg and self.proc and self.proc.poll() is None:
            return
        args = arguments(cfg)
        self._stop()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = str(sock.getsockname()[1])
        self.url = "http://127.0.0.1:" + port
        self.key = secrets.token_urlsafe(32)
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith("LLAMA_")}
        env["LLAMA_API_KEY"] = self.key
        if cfg["device"] == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = "-1"
        self.proc = lanzar(args + ["--port", port], cwd=BINARY.parent, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.monotonic() + 180
        while time.monotonic() < end and not self.stopping.is_set():
            if self.proc.poll() is not None:
                raise EngineError(f"llama-server exit {self.proc.returncode}")
            try:
                if client.get(self.url + "/health", timeout=1, allow_redirects=False).status_code == 200:
                    self.current = cfg
                    return
            except requests.RequestException:
                pass
            self.stopping.wait(.25)
        raise EngineError("llama-server timeout")

    def request(self, payload=None, *, vision=False):
        with self.lock, requests.Session() as client:
            if self.stopping.is_set():
                raise EngineError("shutdown")
            cfg = settings()
            if payload and payload.get("model") and Path(cfg["model"]).stem != payload["model"]:
                raise EngineError("Model changed / Modelo cambiado")
            if vision and not cfg["projector"]:
                raise EngineError("mmproj / Settings → Local inference / Ajustes → Inferencia local")
            client.trust_env = False
            try:
                self._start(cfg, client)
                client.headers["Authorization"] = "Bearer " + self.key
                if payload is None:
                    reply = client.get(self.url + "/v1/models", timeout=8, allow_redirects=False)
                    reply.raise_for_status()
                    if not reply.json()["data"]:
                        raise EngineError("no model")
                    return [Path(cfg["model"]).stem]
                reply = client.post(self.url + "/v1/chat/completions",
                                    json=payload | {"model":"panopticon"}, timeout=(5, 180),
                                    allow_redirects=False)
                reply.raise_for_status()
                return reply.json()["choices"][0]["message"]["content"].strip()
            except (OSError, ValueError, LookupError, AttributeError, TypeError,
                    subprocess.SubprocessError, EngineError) as exc:
                self._stop()
                raise EngineError(str(exc)) from exc
            finally:
                if self.proc:
                    self.generation += 1
                    if self.timer:
                        self.timer.cancel()
                    self.timer = threading.Timer(60 * cfg["idle"], self._expire, (self.generation,))
                    self.timer.daemon = True
                    self.timer.start()


engine = Engine()
atexit.register(engine.close)
